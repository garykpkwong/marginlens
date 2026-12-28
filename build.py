#!/usr/bin/env python3
"""
MarginLens — Zero-Dependency Static Site & Programmatic SEO Generator.

Reads:
  src/config/monetization.json
  src/data/platforms.json
  src/data/niches.json
  src/assets/*

Writes:
  dist/  (81 static HTML pages + assets + sitemap.xml + robots.txt + ads.txt)

Usage:
  python3 build.py
"""
from __future__ import annotations

import argparse
import html
import json
import math
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
DIST = ROOT / "dist"


def esc(text: Any) -> str:
    return html.escape(str(text), quote=True)


def money(val: float) -> str:
    if not math.isfinite(val):
        return "—"
    sign = "-" if val < 0 else ""
    return f"{sign}${abs(val):,.2f}"


def money0(val: float) -> str:
    if not math.isfinite(val):
        return "—"
    sign = "-" if val < 0 else ""
    return f"{sign}${abs(val):,.0f}"


def pct(val: float, digits: int = 1) -> str:
    if not math.isfinite(val):
        return "—"
    return f"{val:.{digits}f}%"


def compute_platform_fees(
    platform: Dict[str, Any],
    niche_id: str,
    price: float,
    shipping_charged: float,
    alt_on: bool = False,
    sec_on: bool = False,
) -> Dict[str, float]:
    f = platform["fees"]
    gross_revenue = max(0.0, price) + max(0.0, shipping_charged)
    overrides = platform.get("categoryReferralOverrides", {})
    referral_pct = float(overrides[niche_id]) if niche_id in overrides else float(f.get("referralPct", 0.0))

    listing_fee = float(f.get("listingFixed", 0.0))
    processing_pct = float(f.get("processingPct", 0.0))
    processing_fixed = float(f.get("processingFixed", 0.0))
    fulfillment_base = float(f.get("fulfillmentFixed", 0.0))
    fulfillment_surcharge_pct = float(f.get("fulfillmentSurchargePct", 0.0))
    capped_addon = 0.0
    flat_replace: Optional[float] = None

    def apply_toggle(ttype: Optional[str], val: float, fixed_val: float, cap_val: Optional[float]) -> None:
        nonlocal referral_pct, processing_pct, processing_fixed, fulfillment_base, capped_addon, flat_replace
        if not ttype:
            return
        if ttype == "addReferralPct":
            referral_pct += val
        elif ttype == "addReferralPctCapped":
            base = gross_revenue if f.get("referralAppliesToShipping") else price
            add = base * (val / 100.0)
            capped_addon += min(add, cap_val) if cap_val else add
        elif ttype == "addProcessingPct":
            processing_pct += val
        elif ttype == "addProcessingCombo":
            processing_pct += val
            processing_fixed += fixed_val
        elif ttype == "addFulfillmentFixed":
            fulfillment_base += val
        elif ttype == "replaceWithFlatPct":
            flat_replace = val

    if alt_on:
        apply_toggle(
            f.get("altToggleType"),
            float(f.get("altToggleValue", 0.0)),
            float(f.get("altToggleFixed", 0.0)),
            f.get("altToggleCap"),
        )
    if sec_on:
        apply_toggle(
            f.get("secondaryToggleType"),
            float(f.get("secondaryToggleValue", 0.0)),
            float(f.get("secondaryToggleFixed", 0.0)),
            f.get("secondaryToggleCap"),
        )

    if flat_replace is not None:
        listing_fee = 0.0
        platform_fee = gross_revenue * (flat_replace / 100.0)
        processing_fee = 0.0
    else:
        ref_base = gross_revenue if f.get("referralAppliesToShipping") else price
        threshold = f.get("referralTierThreshold")
        if threshold and ref_base > float(threshold):
            platform_fee = float(threshold) * (referral_pct / 100.0) + (
                ref_base - float(threshold)
            ) * (float(f.get("referralTierOverPct", referral_pct)) / 100.0)
        else:
            platform_fee = ref_base * (referral_pct / 100.0)
        platform_fee += float(f.get("referralFixed", 0.0)) if ref_base > 0 else 0.0
        platform_fee += capped_addon

        proc_base = gross_revenue if f.get("processingAppliesToShipping") else price
        processing_fee = (proc_base * (processing_pct / 100.0) + processing_fixed) if proc_base > 0 else 0.0

    fulfillment_fee = fulfillment_base * (1.0 + fulfillment_surcharge_pct / 100.0) if fulfillment_base > 0 else 0.0
    total_fees = listing_fee + platform_fee + processing_fee + fulfillment_fee

    return {
        "gross_revenue": gross_revenue,
        "listing_fee": listing_fee,
        "platform_fee": platform_fee,
        "processing_fee": processing_fee,
        "fulfillment_fee": fulfillment_fee,
        "total_fees": total_fees,
    }


def adjusted_shipping_cost(platform_id: str, niche: Dict[str, Any]) -> float:
    base_ship = float(niche["defaults"]["shippingCost"])
    if platform_id == "amazon-fba":
        # Inbound freight / prep cost only (FBA pick/pack/ship modeled separately)
        return 0.0 if niche["id"] == "digital-products" else min(base_ship, 0.95)
    return base_ship


def compute_unit_economics(
    platform: Dict[str, Any],
    niche: Dict[str, Any],
    shipping_override: Optional[float] = None,
) -> Dict[str, float]:
    d = niche["defaults"]
    price = float(d["price"])
    sc = float(d["shippingCharged"])
    cogs = float(d["cogs"])
    pkg = float(d["packaging"])
    ship = shipping_override if shipping_override is not None else adjusted_shipping_cost(platform["id"], niche)
    ret_rate = float(d["returnRate"])
    ret_loss = float(d["returnLossPct"])
    ad_spend = float(d["adSpend"])
    sub = float(platform["defaultMonthlySubscription"])
    orders = max(1, int(d["monthlyOrders"]))

    fee = compute_platform_fees(platform, niche["id"], price, sc)
    gr = fee["gross_revenue"]
    exp_ret = gr * (ret_rate / 100.0) * (ret_loss / 100.0)
    fixed_per_order = sub / orders
    product_ship = cogs + pkg + ship
    contrib = gr - product_ship - fee["total_fees"] - exp_ret - fixed_per_order
    net_profit = contrib - ad_spend
    net_margin = (net_profit / gr * 100.0) if gr > 0 else 0.0
    eff_fee = (fee["total_fees"] / gr * 100.0) if gr > 0 else 0.0
    be_roas = (gr / contrib) if contrib > 0 else math.inf
    total_outlay = product_ship + ad_spend + fee["total_fees"]
    roi_pct = (net_profit / total_outlay * 100.0) if total_outlay > 0 else 0.0

    # Binary search break-even item price
    def profit_at(p: float) -> float:
        pf = compute_platform_fees(platform, niche["id"], p, sc)
        g = pf["gross_revenue"]
        r = g * (ret_rate / 100.0) * (ret_loss / 100.0)
        return g - product_ship - pf["total_fees"] - r - fixed_per_order - ad_spend

    lo, hi = 0.0, max(1500.0, price * 8.0 + 100.0)
    be_price = math.inf
    if profit_at(hi) >= 0:
        for _ in range(60):
            mid = (lo + hi) / 2.0
            if profit_at(mid) >= 0:
                hi = mid
            else:
                lo = mid
        be_price = hi

    return {
        **fee,
        "price": price,
        "shipping_charged": sc,
        "cogs": cogs,
        "packaging": pkg,
        "shipping_cost": ship,
        "expected_return_loss": exp_ret,
        "fixed_per_order": fixed_per_order,
        "ad_spend": ad_spend,
        "orders": float(orders),
        "monthly_sub": sub,
        "contrib": contrib,
        "net_profit": net_profit,
        "net_margin": net_margin,
        "eff_fee": eff_fee,
        "be_roas": be_roas,
        "be_price": be_price,
        "roi_pct": roi_pct,
        "monthly_revenue": gr * orders,
        "monthly_profit": net_profit * orders,
        "annual_profit": net_profit * orders * 12.0,
    }


LOGO_SVG = """<svg class="brand-mark" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32" fill="none" aria-hidden="true">
  <rect width="32" height="32" rx="8" fill="#0B6E4F"/>
  <rect x="6.5" y="10" width="5.5" height="15" rx="2" fill="#A7F3D0"/>
  <rect x="13.25" y="6.5" width="5.5" height="18.5" rx="2" fill="#FFFFFF"/>
  <rect x="20" y="13.5" width="5.5" height="11.5" rx="2" fill="#6EE7B7"/>
</svg>"""


class SiteBuilder:
    def __init__(self, base_path: str = "", site_url: Optional[str] = None) -> None:
        self.config: Dict[str, Any] = json.loads((SRC / "config" / "monetization.json").read_text(encoding="utf-8"))
        self.platforms: List[Dict[str, Any]] = json.loads((SRC / "data" / "platforms.json").read_text(encoding="utf-8"))
        self.niches: List[Dict[str, Any]] = json.loads((SRC / "data" / "niches.json").read_text(encoding="utf-8"))
        self.platform_map = {p["id"]: p for p in self.platforms}
        self.niche_map = {n["id"]: n for n in self.niches}
        self.sitemap_urls: List[Tuple[str, str]] = []  # (path, priority)
        cleaned_base = base_path.strip().rstrip("/")
        if cleaned_base and not cleaned_base.startswith("/"):
            cleaned_base = "/" + cleaned_base
        self.base_path = cleaned_base
        self.site_url = (site_url or self.config["siteUrl"]).rstrip("/")
        self.build_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    def rewrite_base_paths(self, markup: str) -> str:
        if not self.base_path:
            return markup
        # Prefix root-relative href="/..." and src="/..." while leaving "//..." protocol-relative URLs intact
        return re.sub(r'((?:href|src)=")/(?!/)', rf'\1{self.base_path}/', markup)

    def verification_head(self) -> str:
        token = (self.config.get("googleSiteVerification") or "").strip()
        if token:
            return f'<meta name="google-site-verification" content="{esc(token)}">'
        return ""

    def adsense_head(self) -> str:
        ad = self.config.get("adsense", {})
        if ad.get("enabled") and ad.get("publisherId") and "XXXX" not in ad["publisherId"]:
            pid = esc(ad["publisherId"])
            return (
                f'<script async src="https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client={pid}" '
                f'crossorigin="anonymous"></script>'
            )
        return ""

    def ad_slot_html(self, slot_key: str, label: str) -> str:
        ad = self.config.get("adsense", {})
        slot_id = ad.get("slots", {}).get(slot_key, "")
        if ad.get("enabled") and slot_id and "XXXX" not in ad.get("publisherId", ""):
            return f"""<div class="ad-unit" style="margin:24px 0;text-align:center;">
  <ins class="adsbygoogle" style="display:block" data-ad-client="{esc(ad['publisherId'])}" data-ad-slot="{esc(slot_id)}" data-ad-format="auto" data-full-width-responsive="true"></ins>
  <script>(adsbygoogle = window.adsbygoogle || []).push({{}});</script>
</div>"""
        return f'<div class="ad-preview-box">Display Ad Slot ({esc(label)}) — active once AdSense ID is set in <code>src/config/monetization.json</code></div>'

    def sponsor_html(self) -> str:
        sp = self.config.get("sponsor", {})
        if not sp.get("enabled"):
            return ""
        return f"""<div class="sponsor-banner">
  <div>
    <span class="badge badge-healthy" style="margin-bottom:4px;">{esc(sp.get('label', 'Sponsor'))}</span>
    <div style="font-weight:700;font-size:15px;">{esc(sp['headline'])}</div>
    <div style="font-size:13px;color:var(--ink-secondary);">{esc(sp['description'])}</div>
  </div>
  <a class="btn btn-primary" href="{esc(sp['url'])}" rel="sponsored noopener" target="_blank">{esc(sp['cta'])}</a>
</div>"""

    def recommendations_html(self, platform_id: Optional[str] = None) -> str:
        aff = self.config.get("affiliates", {})
        recs = aff.get("recommendations", [])
        if platform_id:
            filtered = [r for r in recs if platform_id in r.get("platforms", [])]
            if len(filtered) >= 3:
                recs = filtered[:3]
            else:
                recs = recs[:3]
        else:
            recs = recs[:3]

        cards = []
        for r in recs:
            aff_url = r.get("affiliateUrl") or ""
            href = aff_url if aff_url else r["url"]
            rel = "sponsored nofollow noopener" if aff_url else "noopener"
            cards.append(f"""<div class="rec-card">
  <div>
    <div class="rec-cat">{esc(r['category'])}</div>
    <h4>{esc(r['name'])}</h4>
    <p>{esc(r['bestFor'])}</p>
  </div>
  <a class="btn btn-sm" href="{esc(href)}" target="_blank" rel="{rel}">{esc(r['cta'])} →</a>
</div>""")

        return f"""<section class="rec-section" aria-label="Recommended seller tools">
  <div class="rec-header">
    <h3 class="rec-title">Tools that protect seller margins</h3>
    <span class="rec-disclosure">{esc(aff.get('disclosureShort', ''))} <a href="/disclaimer/">Disclosure</a></span>
  </div>
  <div class="rec-grid">{''.join(cards)}</div>
</section>"""

    def header_html(self, active: str) -> str:
        def nav_cls(key: str) -> str:
            return "nav-link active" if active == key else "nav-link"

        return f"""<header class="site-header">
  <div class="header-inner">
    <a class="brand-link" href="/">{LOGO_SVG}<span>{esc(self.config['siteName'])}</span></a>
    <button type="button" class="nav-toggle" id="nav-toggle" aria-expanded="false" aria-controls="site-nav">Menu</button>
    <nav class="site-nav" id="site-nav" aria-label="Primary navigation">
      <a class="{nav_cls('home')}" href="/">Profit Calculator</a>
      <a class="{nav_cls('compare')}" href="/compare/">Compare Platforms</a>
      <a class="{nav_cls('roas')}" href="/roas/">Break-Even ROAS</a>
      <a class="{nav_cls('freelance')}" href="/freelance-rate/">Freelance Rate</a>
      <a class="{nav_cls('dir')}" href="/calculators/">All 72 Tools</a>
    </nav>
  </div>
</header>"""

    def footer_html(self) -> str:
        pf_links = "\n".join(
            f'<li><a href="/calculators/{esc(p["id"])}/">{esc(p["shortName"])} Profit Calculator</a></li>'
            for p in self.platforms[:5]
        )
        pf_links_2 = "\n".join(
            f'<li><a href="/calculators/{esc(p["id"])}/">{esc(p["shortName"])} Fee Calculator</a></li>'
            for p in self.platforms[5:]
        )
        return f"""<footer class="site-footer">
  <div class="container">
    <div class="footer-grid">
      <div class="footer-col">
        <a class="brand-link" href="/" style="margin-bottom:10px;">{LOGO_SVG}<span>{esc(self.config['siteName'])}</span></a>
        <p style="font-size:13.5px;margin:8px 0 0;max-width:300px;color:var(--ink-secondary);">
          Free, privacy-first unit economics calculators built for ecommerce sellers, creators, and freelancers. All calculations run locally in your browser—no sign-up, no data stored on our servers.
        </p>
      </div>
      <div class="footer-col">
        <h4>Core Tools</h4>
        <ul>
          <li><a href="/">Unit Economics Workbench</a></li>
          <li><a href="/compare/">Platform Fee Comparator</a></li>
          <li><a href="/roas/">Break-Even ROAS Planner</a></li>
          <li><a href="/freelance-rate/">Freelance Rate Calculator</a></li>
          <li><a href="/calculators/">Browse All 72 Calculators</a></li>
        </ul>
      </div>
      <div class="footer-col">
        <h4>Platforms</h4>
        <ul>
          {pf_links}
          {pf_links_2}
        </ul>
      </div>
      <div class="footer-col">
        <h4>Trust &amp; Legal</h4>
        <ul>
          <li><a href="/about/">About &amp; Methodology</a></li>
          <li><a href="/disclaimer/">Fee &amp; Affiliate Disclosure</a></li>
          <li><a href="/privacy/">Privacy Policy</a></li>
          <li><a href="/terms/">Terms of Use</a></li>
        </ul>
      </div>
    </div>
    <div class="footer-bottom">
      <span>© {self.build_date[:4]} {esc(self.config['siteName'])}. Fee schedules last verified {esc(self.config['lastVerifiedDate'])}.</span>
      <span>Educational estimates only — verify exact fees in your platform dashboard before pricing decisions.</span>
    </div>
  </div>
</footer>"""

    def render_page(
        self,
        rel_path: str,
        title: str,
        description: str,
        active_nav: str,
        body_html: str,
        priority: str = "0.7",
        json_ld: Optional[List[Dict[str, Any]]] = None,
        inline_data: Optional[Dict[str, Any]] = None,
    ) -> None:
        canonical = f"{self.site_url}{rel_path}"
        ld_scripts = ""
        if json_ld:
            for block in json_ld:
                ld_scripts += f'<script type="application/ld+json">{json.dumps(block, ensure_ascii=False)}</script>\n'
        base_script = f"<script>window.__ML_BASE__ = {json.dumps(self.base_path)};</script>"
        data_script = ""
        if inline_data is not None:
            data_script = f"<script>window.__ML_DATA__ = {json.dumps(inline_data, ensure_ascii=False)};</script>"

        doc = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{esc(title)}</title>
  <meta name="description" content="{esc(description)}">
  <link rel="canonical" href="{esc(canonical)}">
  <meta property="og:title" content="{esc(title)}">
  <meta property="og:description" content="{esc(description)}">
  <meta property="og:type" content="website">
  <meta property="og:url" content="{esc(canonical)}">
  <meta name="twitter:card" content="summary_large_image">
  <meta name="theme-color" content="#0B6E4F">
  <link rel="icon" type="image/svg+xml" href="/assets/favicon.svg">
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
  <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap" rel="stylesheet">
  <link rel="stylesheet" href="/assets/styles.css">
  {self.verification_head()}
  {self.adsense_head()}
  {ld_scripts}
</head>
<body>
  {self.header_html(active_nav)}
  <main class="container">
    {body_html}
  </main>
  {self.footer_html()}
  {base_script}
  {data_script}
  <script src="/assets/calculator.js" defer></script>
</body>
</html>
"""
        doc = self.rewrite_base_paths(doc)
        out_file = DIST / rel_path.lstrip("/") / "index.html" if rel_path.endswith("/") else DIST / rel_path.lstrip("/")
        out_file.parent.mkdir(parents=True, exist_ok=True)
        out_file.write_text(doc, encoding="utf-8")
        self.sitemap_urls.append((rel_path, priority))

    def calculator_workbench_html(self, platform: Dict[str, Any], niche: Dict[str, Any]) -> str:
        d = niche["defaults"]
        ship_cost = adjusted_shipping_cost(platform["id"], niche)
        ship_label = "Inbound / FBA prep" if platform["id"] == "amazon-fba" else "Actual shipping cost"
        pre = compute_unit_economics(platform, niche, shipping_override=ship_cost)
        opts = "\n".join(
            f'<option value="{esc(p["id"])}"{" selected" if p["id"] == platform["id"] else ""}>{esc(p["name"])} ({esc(p["badge"])})</option>'
            for p in self.platforms
        )
        verdict_cls = "badge-loss" if pre["net_profit"] < 0 else ("badge-thin" if pre["net_margin"] < 12 else "badge-strong")
        verdict_txt = "Losing money per order" if pre["net_profit"] < 0 else ("Thin margin (<12%)" if pre["net_margin"] < 12 else "Healthy / strong margin")
        hero_cls = "negative" if pre["net_profit"] < 0 else ("thin" if pre["net_margin"] < 12 else "positive")
        be_roas_txt = f"{pre['be_roas']:.2f}×" if math.isfinite(pre["be_roas"]) else "N/A"
        be_price_txt = money(pre["be_price"]) if math.isfinite(pre["be_price"]) else "—"

        return f"""<section id="calculator-app" class="workbench" aria-label="Interactive profit margin calculator">
  <div class="inputs-col">
    <div class="card">
      <div class="card-header">
        <h2 class="card-title">1. Platform &amp; Pricing</h2>
        <span class="card-meta" id="meta-platform-niche" data-niche-label="{esc(niche['shortName'])}">Active: {esc(platform['shortName'])} · {esc(niche['shortName'])}</span>
      </div>
      <div class="form-grid">
        <div class="field full">
          <label for="inp-platform">Selling Platform <a href="{esc(platform['url'])}" target="_blank" rel="noopener" class="field-hint">Official fee sheet ↗</a></label>
          <select id="inp-platform">{opts}</select>
        </div>
        <div class="field">
          <label for="inp-price">Item Selling Price</label>
          <div class="input-wrap has-prefix"><span class="input-prefix">$</span><input id="inp-price" type="number" step="0.01" min="0" value="{d['price']:.2f}"></div>
        </div>
        <div class="field">
          <label for="inp-shipping-charged">Shipping Charged to Buyer</label>
          <div class="input-wrap has-prefix"><span class="input-prefix">$</span><input id="inp-shipping-charged" type="number" step="0.01" min="0" value="{d['shippingCharged']:.2f}"></div>
        </div>
      </div>
      <div class="toggle-group">
        <label class="toggle-item" id="wrap-alt-toggle">
          <input type="checkbox" id="inp-alt-toggle">
          <span class="toggle-text"><strong id="lbl-alt-toggle">{esc(platform['fees'].get('altToggleLabel', ''))}</strong><span id="desc-alt-toggle">{esc(platform['fees'].get('altToggleDescription', ''))}</span></span>
        </label>
        <label class="toggle-item" id="wrap-sec-toggle">
          <input type="checkbox" id="inp-sec-toggle">
          <span class="toggle-text"><strong id="lbl-sec-toggle">{esc(platform['fees'].get('secondaryToggleLabel', ''))}</strong><span id="desc-sec-toggle">{esc(platform['fees'].get('secondaryToggleDescription', ''))}</span></span>
        </label>
      </div>
    </div>

    <div class="card">
      <div class="card-header">
        <h2 class="card-title">2. Product &amp; Fulfillment Costs</h2>
        <span class="card-meta">Per unit sold</span>
      </div>
      <div class="form-grid three">
        <div class="field">
          <label for="inp-cogs">Product Cost (COGS)</label>
          <div class="input-wrap has-prefix"><span class="input-prefix">$</span><input id="inp-cogs" type="number" step="0.01" min="0" value="{d['cogs']:.2f}"></div>
        </div>
        <div class="field">
          <label for="inp-packaging">Packaging</label>
          <div class="input-wrap has-prefix"><span class="input-prefix">$</span><input id="inp-packaging" type="number" step="0.01" min="0" value="{d['packaging']:.2f}"></div>
        </div>
        <div class="field">
          <label for="inp-shipping-cost" id="lbl-shipping-cost">{esc(ship_label)}</label>
          <div class="input-wrap has-prefix"><span class="input-prefix">$</span><input id="inp-shipping-cost" type="number" step="0.01" min="0" value="{ship_cost:.2f}"></div>
        </div>
      </div>
    </div>

    <div class="card">
      <div class="card-header">
        <h2 class="card-title">3. Ads, Returns &amp; Overhead</h2>
        <span class="card-meta">The hidden profit leaks</span>
      </div>
      <div class="form-grid">
        <div class="field">
          <label for="inp-ad-spend">Ad Spend / CAC <span class="field-hint">per order</span></label>
          <div class="input-wrap has-prefix"><span class="input-prefix">$</span><input id="inp-ad-spend" type="number" step="0.01" min="0" value="{d['adSpend']:.2f}"></div>
        </div>
        <div class="field">
          <label for="inp-monthly-orders">Monthly Orders</label>
          <input id="inp-monthly-orders" type="number" step="1" min="1" value="{int(d['monthlyOrders'])}">
        </div>
        <div class="field">
          <label for="inp-return-rate">Return / Refund Rate</label>
          <div class="input-wrap has-suffix"><input id="inp-return-rate" type="number" step="0.5" min="0" max="95" value="{d['returnRate']:.1f}"><span class="input-suffix">%</span></div>
        </div>
        <div class="field">
          <label for="inp-return-loss">Unrecovered Loss / Return</label>
          <div class="input-wrap has-suffix"><input id="inp-return-loss" type="number" step="1" min="0" max="100" value="{d['returnLossPct']:.0f}"><span class="input-suffix">%</span></div>
        </div>
        <div class="field full">
          <label for="inp-monthly-sub">Monthly Platform / App Subscription <span class="field-hint">amortized across orders</span></label>
          <div class="input-wrap has-prefix"><span class="input-prefix">$</span><input id="inp-monthly-sub" type="number" step="1" min="0" value="{platform['defaultMonthlySubscription']:.2f}"></div>
        </div>
      </div>
    </div>

    <div class="card no-print">
      <div class="card-header" style="margin-bottom:10px;">
        <h2 class="card-title">Saved Scenarios (Local Browser)</h2>
        <button type="button" class="btn btn-sm btn-primary" id="btn-save-scenario">+ Save Current SKU</button>
      </div>
      <div id="scenario-list" class="scenario-list"></div>
    </div>
  </div>

  <aside class="results-panel" aria-live="polite">
    <div class="profit-banner">
      <div class="verdict-row">
        <span class="verdict-label">Net Profit Per Order</span>
        <span id="out-verdict-badge" class="badge {verdict_cls}">{verdict_txt}</span>
      </div>
      <div id="out-net-profit" class="hero-profit {hero_cls}">{money(pre['net_profit'])}</div>
      <div id="out-profit-sub" class="hero-profit-sub">{pct(pre['net_margin'])} net margin on {money(pre['gross_revenue'])} collected · {esc(platform['shortName'])}</div>

      <div class="kpi-grid">
        <div class="kpi-tile">
          <div class="kpi-tile-label">Break-Even ROAS</div>
          <div id="out-be-roas" class="kpi-value">{be_roas_txt}</div>
          <div id="out-be-roas-hint" class="kpi-hint">Max CPA: {money(max(0.0, pre['contrib']))}</div>
        </div>
        <div class="kpi-tile">
          <div class="kpi-tile-label">Break-Even Price</div>
          <div id="out-be-price" class="kpi-value">{be_price_txt}</div>
          <div id="out-be-price-hint" class="kpi-hint">Current price: {money(pre['price'])}</div>
        </div>
        <div class="kpi-tile">
          <div class="kpi-tile-label">Effective Fee Rate</div>
          <div id="out-fee-pct" class="kpi-value">{pct(pre['eff_fee'])}</div>
          <div id="out-fee-hint" class="kpi-hint">{money(pre['total_fees'])} per order</div>
        </div>
        <div class="kpi-tile">
          <div class="kpi-tile-label">Net Return on Outlay</div>
          <div id="out-roi" class="kpi-value">{pct(pre['roi_pct'])}</div>
          <div id="out-roi-hint" class="kpi-hint">{f"Ad ROAS: {(pre['gross_revenue']/pre['ad_spend']):.2f}×" if pre['ad_spend'] > 0 else "No paid ad spend"}</div>
        </div>
      </div>

      <div class="stack-section">
        <div class="stack-title"><span>Where every dollar goes</span><span>100% Order Allocation</span></div>
        <div class="stack-bar" role="img" aria-label="Order cost and profit breakdown bar">
          <div id="seg-cogs" class="stack-seg seg-cogs" style="width:25%"></div>
          <div id="seg-fulfill" class="stack-seg seg-fulfill" style="width:10%"></div>
          <div id="seg-fees" class="stack-seg seg-fees" style="width:12%"></div>
          <div id="seg-returns" class="stack-seg seg-returns" style="width:5%"></div>
          <div id="seg-ads" class="stack-seg seg-ads" style="width:18%"></div>
          <div id="seg-profit" class="stack-seg seg-profit" style="width:30%"></div>
        </div>
        <div class="stack-legend">
          <span class="legend-item"><span class="legend-dot seg-cogs"></span>COGS <strong id="leg-cogs">{money(pre['cogs'] + pre['packaging'])}</strong></span>
          <span class="legend-item"><span class="legend-dot seg-fulfill"></span>Shipping/FBA <strong id="leg-fulfill">{money(pre['shipping_cost'] + pre['fulfillment_fee'])}</strong></span>
          <span class="legend-item"><span class="legend-dot seg-fees"></span>Fees <strong id="leg-fees">{money(pre['listing_fee'] + pre['platform_fee'] + pre['processing_fee'] + pre['fixed_per_order'])}</strong></span>
          <span class="legend-item"><span class="legend-dot seg-returns"></span>Returns <strong id="leg-returns">{money(pre['expected_return_loss'])}</strong></span>
          <span class="legend-item"><span class="legend-dot seg-ads"></span>Ads <strong id="leg-ads">{money(pre['ad_spend'])}</strong></span>
          <span class="legend-item"><span class="legend-dot seg-profit"></span>Profit <strong id="leg-profit">{money(max(0.0, pre['net_profit']))}</strong></span>
        </div>
      </div>

      <div class="ledger">
        <div class="ledger-row"><span>Gross Revenue Collected</span><span id="led-rev" class="ledger-val">{money(pre['gross_revenue'])}</span></div>
        <div class="ledger-row"><span>COGS &amp; Packaging</span><span id="led-cogs" class="ledger-val neg">−{money(pre['cogs'] + pre['packaging'])}</span></div>
        <div class="ledger-row"><span>Seller Shipping / Inbound</span><span id="led-ship" class="ledger-val neg">−{money(pre['shipping_cost'])}</span></div>
        <div class="ledger-row"><span>Listing Fee</span><span id="led-listing" class="ledger-val neg">−{money(pre['listing_fee'])}</span></div>
        <div class="ledger-row"><span>Platform / Referral Fee</span><span id="led-platform" class="ledger-val neg">−{money(pre['platform_fee'])}</span></div>
        <div class="ledger-row"><span>Payment Processing</span><span id="led-processing" class="ledger-val neg">−{money(pre['processing_fee'])}</span></div>
        <div class="ledger-row"><span>FBA Fulfillment + Surcharge</span><span id="led-fulfill" class="ledger-val neg">−{money(pre['fulfillment_fee'])}</span></div>
        <div class="ledger-row"><span>Expected Return Loss</span><span id="led-returns" class="ledger-val neg">−{money(pre['expected_return_loss'])}</span></div>
        <div class="ledger-row"><span>Amortized Subscription</span><span id="led-fixed" class="ledger-val neg">−{money(pre['fixed_per_order'])}</span></div>
        <div class="ledger-row"><span>Ad Spend / CAC</span><span id="led-ads" class="ledger-val neg">−{money(pre['ad_spend'])}</span></div>
        <div class="ledger-row total"><span>Net Profit per Order</span><span id="led-net" class="ledger-val {'pos' if pre['net_profit'] >= 0 else 'neg'}">{money(pre['net_profit'])}</span></div>
      </div>

      <div class="action-row">
        <button type="button" class="btn btn-primary" id="btn-share">Copy Share Link</button>
        <button type="button" class="btn" id="btn-csv">Export CSV</button>
        <button type="button" class="btn" id="btn-print">Print / PDF</button>
      </div>
      <div id="action-toast" class="toast" role="status"></div>
    </div>
  </aside>
</section>

<section class="monthly-strip" aria-label="Monthly and annual projections">
  <div class="stat-card"><div class="stat-label">Monthly Revenue</div><div id="out-mo-rev" class="stat-value">{money0(pre['monthly_revenue'])}</div><div class="stat-note">Gross buyer payments</div></div>
  <div class="stat-card"><div class="stat-label">Monthly Net Profit</div><div id="out-mo-profit" class="stat-value" style="color:var(--brand)">{money0(pre['monthly_profit'])}</div><div class="stat-note">After fees, ads &amp; returns</div></div>
  <div class="stat-card"><div class="stat-label">Annualized Profit</div><div id="out-yr-profit" class="stat-value">{money0(pre['annual_profit'])}</div><div class="stat-note">Run-rate at constant volume</div></div>
  <div class="stat-card"><div class="stat-label">Monthly Platform Fees</div><div id="out-mo-fees" class="stat-value" style="color:var(--amber)">{money0(pre['total_fees'] * pre['orders'] + pre['monthly_sub'])}</div><div class="stat-note">Fees + subscription combined</div></div>
</section>

{self.ad_slot_html('belowCalculator', 'Below Calculator Leaderboard')}

<section class="two-col section">
  <div class="card">
    <div class="card-header">
      <h2 class="card-title">Price × Ad Spend Sensitivity Matrix</h2>
      <span class="card-meta">Net profit / order &amp; margin %</span>
    </div>
    <div id="sensitivity-matrix" class="table-scroll"></div>
  </div>
  <div class="card">
    <div class="card-header">
      <h2 class="card-title">Same Product Across All 8 Platforms</h2>
      <a href="/compare/" class="card-meta">Full comparator →</a>
    </div>
    <div class="table-scroll">
      <table class="data-table">
        <thead><tr><th>Platform</th><th class="num">Fees</th><th class="num">Fee %</th><th class="num">Net Profit</th><th class="num">Margin</th></tr></thead>
        <tbody id="mini-compare-body"></tbody>
      </table>
    </div>
  </div>
</section>"""

    def faq_schema(self, faqs: List[Tuple[str, str]]) -> Dict[str, Any]:
        return {
            "@context": "https://schema.org",
            "@type": "FAQPage",
            "mainEntity": [
                {
                    "@type": "Question",
                    "name": q,
                    "acceptedAnswer": {"@type": "Answer", "text": a},
                }
                for q, a in faqs
            ],
        }

    def breadcrumb_schema(self, trail: List[Tuple[str, str]]) -> Dict[str, Any]:
        return {
            "@context": "https://schema.org",
            "@type": "BreadcrumbList",
            "itemListElement": [
                {
                    "@type": "ListItem",
                    "position": idx + 1,
                    "name": name,
                    "item": f"{self.site_url}{path}",
                }
                for idx, (name, path) in enumerate(trail)
            ],
        }

    def build_faqs_html(self, faqs: List[Tuple[str, str]]) -> str:
        items = "\n".join(
            f'<details class="faq-item"><summary>{esc(q)}</summary><p>{esc(a)}</p></details>'
            for q, a in faqs
        )
        return f'<section class="section"><h2 class="section-heading">Frequently Asked Questions</h2><div class="faq-list">{items}</div></section>'

    # ------------------------------------------------------------------
    # PAGES
    # ------------------------------------------------------------------
    def build_home(self) -> None:
        default_p = self.platform_map["shopify"]
        default_n = self.niche_map["apparel"]
        pills = "\n".join(
            f'<a class="pill-link" href="/calculators/{esc(p["id"])}/">{esc(p["shortName"])}</a>'
            for p in self.platforms
        )
        platform_cards = []
        for p in self.platforms:
            sample = compute_unit_economics(p, default_n)
            platform_cards.append(f"""<a class="dir-card" href="/calculators/{esc(p['id'])}/">
  <div>
    <span class="badge badge-neutral" style="margin-bottom:8px;">{esc(p['badge'])}</span>
    <h3>{esc(p['name'])} Profit Calculator</h3>
    <p>{esc(p['summary'])}</p>
  </div>
  <div class="dir-meta"><span>Apparel fee: {pct(sample['eff_fee'])}</span><span>Open →</span></div>
</a>""")

        faqs = [
            (
                "How is Break-Even ROAS calculated?",
                "Break-Even ROAS equals Gross Revenue Collected divided by Unit Contribution Margin before ads (Revenue minus COGS, packaging, shipping, platform fees, payment processing, expected return loss, and amortized subscriptions). For example, if you collect $58 and keep $20 before ads, your Break-Even ROAS is 2.90×.",
            ),
            (
                "Does MarginLens send my product pricing or costs to a server?",
                "No. Every calculation runs 100% client-side in your browser using JavaScript. Saved scenarios live strictly in your device's localStorage and are never uploaded anywhere.",
            ),
            (
                "Which ecommerce platform has the lowest selling fees in 2026?",
                "For pure payment processing with zero marketplace commission, Stripe Direct (2.9% + $0.30) and self-hosted WooCommerce/Shopify Basic (2.9% + $0.30 plus monthly hosting/subscription) yield the lowest per-order fees. Marketplaces like Amazon FBA, eBay, Etsy, and TikTok Shop charge higher percentages in exchange for built-in buyer traffic.",
            ),
            (
                "Why include return rate and unrecovered loss %?",
                "A high return rate—such as 20%–35% in apparel—quietly destroys paper gross margins. Modeling unrecovered loss (reverse shipping, restocking, damaged items) shows true cash profit per order rather than overly optimistic checkout revenue.",
            ),
        ]

        body = f"""<section class="page-hero">
  <span class="eyebrow">Free · Privacy-First · 2026 Verified Fee Schedules</span>
  <h1 class="page-title">Know your true net profit before you spend a dollar on ads.</h1>
  <p class="page-subtitle">Model exact marketplace fees, payment processing, shipping, returns, subscriptions, and paid CAC across 8 selling platforms and 8 product niches—instantly, with zero sign-up.</p>
  <div class="hero-pills">
    {pills}
    <a class="pill-link" href="/compare/" style="border-color:var(--brand);color:var(--brand);font-weight:700;">Compare All 8 →</a>
  </div>
</section>

{self.calculator_workbench_html(default_p, default_n)}
{self.sponsor_html()}
{self.recommendations_html('shopify')}

<section class="section">
  <h2 class="section-heading">Pick Your Platform Calculator</h2>
  <p class="section-sub">Each platform hub ships with pre-loaded fee rules, toggleable surcharges (Offsite Ads, Peak FBA, Creator Affiliates, Discover), and niche-specific unit economics guides.</p>
  <div class="four-col">{''.join(platform_cards)}</div>
</section>

<section class="two-col section">
  <div class="card">
    <h2 class="card-title" style="margin-bottom:8px;">All-Platform Side-by-Side Comparator</h2>
    <p style="font-size:14px;color:var(--ink-secondary);margin:0 0 14px;">Enter one SKU and rank net profit across Shopify, Etsy, Amazon FBA, TikTok Shop, eBay, WooCommerce, Gumroad, and Stripe simultaneously.</p>
    <a class="btn btn-primary" href="/compare/">Open Platform Comparator →</a>
  </div>
  <div class="card">
    <h2 class="card-title" style="margin-bottom:8px;">Break-Even ROAS &amp; Freelance Rate Tools</h2>
    <p style="font-size:14px;color:var(--ink-secondary);margin:0 0 14px;">Plan profitable paid media funnels with CPM/CTR/CVR simulation, or calculate minimum viable hourly and project rates for agency &amp; freelance work.</p>
    <div style="display:flex;gap:8px;flex-wrap:wrap;">
      <a class="btn" href="/roas/">ROAS Planner →</a>
      <a class="btn" href="/freelance-rate/">Freelance Rate →</a>
    </div>
  </div>
</section>

{self.ad_slot_html('inContent', 'In-Content Banner')}
{self.build_faqs_html(faqs)}"""

        self.render_page(
            rel_path="/",
            title="MarginLens — Free Ecommerce Profit Margin, Fee & Break-Even ROAS Calculator",
            description="Calculate true net profit per order, marketplace fees, break-even ROAS, and break-even price across Shopify, Etsy, Amazon FBA, TikTok Shop, eBay, WooCommerce, Gumroad, and Stripe.",
            active_nav="home",
            body_html=body,
            priority="1.0",
            json_ld=[
                {
                    "@context": "https://schema.org",
                    "@type": "WebApplication",
                    "name": "MarginLens Profit Margin Calculator",
                    "url": f"{self.site_url}/",
                    "applicationCategory": "BusinessApplication",
                    "operatingSystem": "All",
                    "offers": {"@type": "Offer", "price": "0", "priceCurrency": "USD"},
                },
                self.faq_schema(faqs),
            ],
            inline_data={
                "platforms": self.platforms,
                "defaultPlatformId": "shopify",
                "defaultNicheId": "apparel",
            },
        )

    def build_compare(self) -> None:
        faqs = [
            (
                "Does this comparator account for Amazon FBA replacing outbound shipping?",
                "Yes. You enter your standard direct carrier shipping cost for non-FBA channels and a separate inbound/prep cost for Amazon FBA, preventing double-counting fulfillment charges.",
            ),
            (
                "Should I choose the platform with the lowest fees?",
                "Not automatically. Marketplaces like Amazon, Etsy, and TikTok Shop charge higher fees because they bring built-in buyer intent or creator discovery. Compare net profit AFTER realistic ad spend / CAC for each channel.",
            ),
        ]
        body = f"""<section class="page-hero">
  <div class="breadcrumbs"><a href="/">Home</a><span>/</span><span>Compare Platforms</span></div>
  <span class="eyebrow">Side-by-Side Analysis</span>
  <h1 class="page-title">Compare Profit &amp; Fees Across All 8 Platforms</h1>
  <p class="page-subtitle">Enter one product's pricing, COGS, shipping, return rate, and ad spend to see exactly how much you keep on every channel—ranked from highest to lowest net profit.</p>
</section>

<section id="compare-app">
  <div class="card" style="margin-bottom:20px;">
    <div class="form-grid three">
      <div class="field"><label for="cmp-price">Selling Price</label><div class="input-wrap has-prefix"><span class="input-prefix">$</span><input id="cmp-price" type="number" step="0.01" min="0" value="58.00"></div></div>
      <div class="field"><label for="cmp-shipping-charged">Shipping Charged</label><div class="input-wrap has-prefix"><span class="input-prefix">$</span><input id="cmp-shipping-charged" type="number" step="0.01" min="0" value="0.00"></div></div>
      <div class="field"><label for="cmp-cogs">Product Cost (COGS)</label><div class="input-wrap has-prefix"><span class="input-prefix">$</span><input id="cmp-cogs" type="number" step="0.01" min="0" value="18.00"></div></div>
      <div class="field"><label for="cmp-packaging">Packaging</label><div class="input-wrap has-prefix"><span class="input-prefix">$</span><input id="cmp-packaging" type="number" step="0.01" min="0" value="1.50"></div></div>
      <div class="field"><label for="cmp-shipping-cost">Self-Fulfilled Shipping</label><div class="input-wrap has-prefix"><span class="input-prefix">$</span><input id="cmp-shipping-cost" type="number" step="0.01" min="0" value="5.40"></div></div>
      <div class="field"><label for="cmp-fba-inbound">Amazon FBA Inbound/Prep</label><div class="input-wrap has-prefix"><span class="input-prefix">$</span><input id="cmp-fba-inbound" type="number" step="0.01" min="0" value="0.90"></div></div>
      <div class="field"><label for="cmp-ad-spend">Ad Spend / CAC</label><div class="input-wrap has-prefix"><span class="input-prefix">$</span><input id="cmp-ad-spend" type="number" step="0.01" min="0" value="10.00"></div></div>
      <div class="field"><label for="cmp-return-rate">Return Rate</label><div class="input-wrap has-suffix"><input id="cmp-return-rate" type="number" step="0.5" min="0" max="95" value="8.0"><span class="input-suffix">%</span></div></div>
      <div class="field"><label for="cmp-return-loss">Loss % per Return</label><div class="input-wrap has-suffix"><input id="cmp-return-loss" type="number" step="1" min="0" max="100" value="35"><span class="input-suffix">%</span></div></div>
      <div class="field"><label for="cmp-orders">Monthly Orders</label><input id="cmp-orders" type="number" step="1" min="1" value="200"></div>
      <div class="field full" style="justify-content:center;">
        <label class="toggle-item" style="margin:0;">
          <input type="checkbox" id="cmp-include-subs" checked>
          <span class="toggle-text"><strong>Include monthly platform subscriptions</strong><span>Amortizes Shopify ($39), Amazon Pro ($39.99), and WooCommerce hosting ($35) across your monthly order volume.</span></span>
        </label>
      </div>
    </div>
  </div>

  <div class="three-col" style="margin-bottom:20px;">
    <div class="stat-card"><div class="stat-label">Most Profitable</div><div id="cmp-best-name" class="stat-value" style="color:var(--brand)">—</div><div id="cmp-best-profit" class="stat-note">—</div></div>
    <div class="stat-card"><div class="stat-label">Spread (Best vs Worst)</div><div id="cmp-spread" class="stat-value">—</div><div id="cmp-spread-monthly" class="stat-note">—</div></div>
    <div class="stat-card"><div class="stat-label">Highest-Cost Channel</div><div id="cmp-worst-name" class="stat-value" style="color:var(--rose)">—</div><div id="cmp-worst-profit" class="stat-note">—</div></div>
  </div>

  <div class="card">
    <div class="table-scroll">
      <table class="data-table">
        <thead><tr><th>Rank</th><th>Platform</th><th class="num">Total Fees</th><th class="num">BE ROAS</th><th class="num">Net / Order</th><th class="num">Monthly Profit</th><th>Relative Profit</th></tr></thead>
        <tbody id="compare-table-body"></tbody>
      </table>
    </div>
  </div>
</section>

{self.ad_slot_html('belowCalculator', 'Comparator Footer Banner')}
{self.recommendations_html('shopify')}
{self.build_faqs_html(faqs)}"""

        self.render_page(
            rel_path="/compare/",
            title="Compare Ecommerce Platform Fees & Profit: Shopify vs Etsy vs Amazon FBA vs TikTok Shop",
            description="Side-by-side profit margin and fee comparator for Shopify, Etsy, Amazon FBA, TikTok Shop, eBay, WooCommerce, Gumroad, and Stripe Direct.",
            active_nav="compare",
            body_html=body,
            priority="0.9",
            json_ld=[self.breadcrumb_schema([("Home", "/"), ("Compare Platforms", "/compare/")]), self.faq_schema(faqs)],
            inline_data={"platforms": self.platforms},
        )

    def build_roas(self) -> None:
        faqs = [
            (
                "What is a good target ROAS vs break-even ROAS?",
                "Break-even ROAS covers product cost, fulfillment, and fees with $0 net profit left. To hit a healthy 15%–25% net margin, your Target ROAS generally needs to sit 30%–60% above Break-Even ROAS—unless high repeat purchase LTV offsets first-order acquisition.",
            ),
            (
                "How do CPM, CTR, and CVR determine my projected CPA?",
                "Cost Per Click = CPM / (1,000 × CTR). Customer Acquisition Cost (CPA) = CPC / Conversion Rate (CVR). Improving creative CTR or landing-page CVR by even 25% can cut CPA drastically.",
            ),
        ]
        body = f"""<section class="page-hero">
  <div class="breadcrumbs"><a href="/">Home</a><span>/</span><span>Break-Even ROAS</span></div>
  <span class="eyebrow">Paid Media Planning</span>
  <h1 class="page-title">Break-Even ROAS, Target CPA &amp; Ad Funnel Planner</h1>
  <p class="page-subtitle">Calculate the exact minimum ROAS needed to stop losing money on Meta, Google, or TikTok ads—and simulate expected profit from CPM, CTR, and conversion rate.</p>
</section>

<section id="roas-app" class="workbench">
  <div class="inputs-col">
    <div class="card">
      <div class="card-header"><h2 class="card-title">Unit Economics</h2><span class="card-meta">Before ad spend</span></div>
      <div class="form-grid">
        <div class="field"><label for="roas-aov">Average Order Value (AOV)</label><div class="input-wrap has-prefix"><span class="input-prefix">$</span><input id="roas-aov" type="number" step="0.01" min="0" value="68.00"></div></div>
        <div class="field"><label for="roas-cogs">Product Cost (COGS)</label><div class="input-wrap has-prefix"><span class="input-prefix">$</span><input id="roas-cogs" type="number" step="0.01" min="0" value="19.00"></div></div>
        <div class="field"><label for="roas-ship">Shipping &amp; Packaging</label><div class="input-wrap has-prefix"><span class="input-prefix">$</span><input id="roas-ship" type="number" step="0.01" min="0" value="6.50"></div></div>
        <div class="field"><label for="roas-target-margin">Desired Net Profit Margin</label><div class="input-wrap has-suffix"><input id="roas-target-margin" type="number" step="1" min="0" max="80" value="18"><span class="input-suffix">%</span></div></div>
        <div class="field"><label for="roas-fee-pct">Total Fee % (platform + card)</label><div class="input-wrap has-suffix"><input id="roas-fee-pct" type="number" step="0.1" min="0" max="60" value="2.9"><span class="input-suffix">%</span></div></div>
        <div class="field"><label for="roas-fee-fix">Fixed Fee / Order</label><div class="input-wrap has-prefix"><span class="input-prefix">$</span><input id="roas-fee-fix" type="number" step="0.01" min="0" value="0.30"></div></div>
      </div>
    </div>

    <div class="card">
      <div class="card-header"><h2 class="card-title">Ad Funnel Simulator</h2><span class="card-meta">Meta / TikTok / Google benchmarks</span></div>
      <div class="form-grid">
        <div class="field"><label for="roas-budget">Monthly Ad Budget</label><div class="input-wrap has-prefix"><span class="input-prefix">$</span><input id="roas-budget" type="number" step="100" min="0" value="5000"></div></div>
        <div class="field"><label for="roas-cpm">CPM (Cost / 1,000 impr.)</label><div class="input-wrap has-prefix"><span class="input-prefix">$</span><input id="roas-cpm" type="number" step="0.5" min="0.5" value="14.00"></div></div>
        <div class="field"><label for="roas-ctr">Link CTR</label><div class="input-wrap has-suffix"><input id="roas-ctr" type="number" step="0.1" min="0.05" value="1.6"><span class="input-suffix">%</span></div></div>
        <div class="field"><label for="roas-cvr">Store Conversion Rate</label><div class="input-wrap has-suffix"><input id="roas-cvr" type="number" step="0.1" min="0.05" value="2.4"><span class="input-suffix">%</span></div></div>
      </div>
    </div>
  </div>

  <aside class="results-panel">
    <div class="profit-banner">
      <div class="verdict-label">Projected Monthly Campaign Profit</div>
      <div id="out-roas-profit" class="hero-profit positive">—</div>
      <div id="out-roas-profit-sub" class="hero-profit-sub">—</div>
      <div class="kpi-grid">
        <div class="kpi-tile"><div class="kpi-tile-label">Break-Even ROAS</div><div id="out-roas-be" class="kpi-value">—</div><div id="out-roas-be-cpa" class="kpi-hint">—</div></div>
        <div class="kpi-tile"><div class="kpi-tile-label">Target Profit ROAS</div><div id="out-roas-target" class="kpi-value">—</div><div id="out-roas-target-cpa" class="kpi-hint">—</div></div>
        <div class="kpi-tile"><div class="kpi-tile-label">Simulated ROAS</div><div id="out-roas-sim" class="kpi-value">—</div><div id="out-roas-cpa-proj" class="kpi-hint">—</div></div>
        <div class="kpi-tile"><div class="kpi-tile-label">Unit Contribution</div><div id="out-roas-contrib" class="kpi-value">—</div><div class="kpi-hint">Before ad spend</div></div>
      </div>
      <div class="ledger">
        <div class="ledger-row"><span>Estimated CPC</span><span id="out-roas-cpc" class="ledger-val">—</span></div>
        <div class="ledger-row"><span>Projected Orders / Month</span><span id="out-roas-orders" class="ledger-val">—</span></div>
      </div>
      <div class="action-row">
        <a class="btn btn-primary" href="/compare/">Compare Platform Fees →</a>
        <a class="btn" href="/">Full Unit Economics</a>
      </div>
    </div>
  </aside>
</section>

{self.ad_slot_html('belowCalculator', 'ROAS Below Tool Banner')}
{self.recommendations_html('shopify')}
{self.build_faqs_html(faqs)}"""

        self.render_page(
            rel_path="/roas/",
            title="Break-Even ROAS, Target CPA & Paid Ad Funnel Calculator — MarginLens",
            description="Find your exact break-even ROAS, target profitable CPA, and simulate Meta/TikTok/Google ad campaign profit from CPM, CTR, and conversion rate.",
            active_nav="roas",
            body_html=body,
            priority="0.9",
            json_ld=[self.breadcrumb_schema([("Home", "/"), ("Break-Even ROAS", "/roas/")]), self.faq_schema(faqs)],
        )

    def build_freelance(self) -> None:
        faqs = [
            (
                "Why is billable utilization usually 60%–70% instead of 100%?",
                "Independent consultants and agencies spend 30%–40% of working hours on sales proposals, client calls, invoicing, bookkeeping, marketing, and admin. Dividing target revenue by 2,080 hours drastically underprices your time.",
            ),
            (
                "How much tax reserve should solo freelancers model?",
                "Rates vary heavily by country and legal structure, but US solo operators commonly set aside 25%–32% to cover self-employment, federal, and state taxes. Always confirm exact obligations with a qualified accountant.",
            ),
        ]
        body = f"""<section class="page-hero">
  <div class="breadcrumbs"><a href="/">Home</a><span>/</span><span>Freelance Rate Calculator</span></div>
  <span class="eyebrow">Services &amp; Agency Tool</span>
  <h1 class="page-title">Freelance &amp; Agency Hourly / Project Rate Calculator</h1>
  <p class="page-subtitle">Work backward from your desired take-home pay, taxes, overhead, vacation weeks, and realistic billable utilization to find your true minimum hourly, day, and project rate.</p>
</section>

<section id="freelance-app" class="workbench">
  <div class="inputs-col">
    <div class="card">
      <div class="card-header"><h2 class="card-title">Income, Tax &amp; Expenses</h2></div>
      <div class="form-grid">
        <div class="field"><label for="fr-income">Target Annual Take-Home</label><div class="input-wrap has-prefix"><span class="input-prefix">$</span><input id="fr-income" type="number" step="1000" min="0" value="95000"></div></div>
        <div class="field"><label for="fr-expenses">Annual Business Overhead</label><div class="input-wrap has-prefix"><span class="input-prefix">$</span><input id="fr-expenses" type="number" step="500" min="0" value="12000"></div></div>
        <div class="field"><label for="fr-tax">Estimated Tax Reserve</label><div class="input-wrap has-suffix"><input id="fr-tax" type="number" step="1" min="0" max="60" value="28"><span class="input-suffix">%</span></div></div>
        <div class="field"><label for="fr-margin">Agency Profit Buffer</label><div class="input-wrap has-suffix"><input id="fr-margin" type="number" step="1" min="0" max="60" value="15"><span class="input-suffix">%</span></div></div>
      </div>
    </div>
    <div class="card">
      <div class="card-header"><h2 class="card-title">Schedule &amp; Project Quote</h2></div>
      <div class="form-grid">
        <div class="field"><label for="fr-weeks">Working Weeks / Year</label><input id="fr-weeks" type="number" step="1" min="1" max="52" value="48"></div>
        <div class="field"><label for="fr-hours">Working Hours / Week</label><input id="fr-hours" type="number" step="1" min="1" max="80" value="40"></div>
        <div class="field"><label for="fr-util">Billable Utilization</label><div class="input-wrap has-suffix"><input id="fr-util" type="number" step="5" min="10" max="100" value="65"><span class="input-suffix">%</span></div></div>
        <div class="field"><label for="fr-proj-hours">Estimated Project Hours</label><input id="fr-proj-hours" type="number" step="1" min="1" value="25"></div>
      </div>
    </div>
  </div>

  <aside class="results-panel">
    <div class="profit-banner">
      <div class="verdict-label">Minimum Viable Hourly Rate</div>
      <div id="out-fr-hourly" class="hero-profit positive">—</div>
      <div id="out-fr-sub" class="hero-profit-sub">—</div>
      <div class="kpi-grid">
        <div class="kpi-tile"><div class="kpi-tile-label">Day Rate (8 hrs)</div><div id="out-fr-day" class="kpi-value">—</div></div>
        <div class="kpi-tile"><div class="kpi-tile-label">Billable Hours / Yr</div><div id="out-fr-billable" class="kpi-value">—</div></div>
        <div class="kpi-tile"><div class="kpi-tile-label">Required Gross Revenue</div><div id="out-fr-gross" class="kpi-value">—</div></div>
        <div class="kpi-tile"><div class="kpi-tile-label">Monthly Target</div><div id="out-fr-monthly" class="kpi-value">—</div></div>
      </div>
      <div class="ledger">
        <div class="ledger-row total"><span>Baseline Fixed Project Quote</span><span id="out-fr-proj" class="ledger-val pos">—</span></div>
        <div class="ledger-row"><span>Recommended Range</span><span id="out-fr-proj-range" class="ledger-val">—</span></div>
      </div>
    </div>
  </aside>
</section>

{self.recommendations_html('stripe-direct')}
{self.build_faqs_html(faqs)}"""

        self.render_page(
            rel_path="/freelance-rate/",
            title="Freelance & Agency Hourly / Project Rate Calculator — MarginLens",
            description="Calculate your minimum sustainable freelance hourly rate, day rate, monthly retainer target, and fixed project quote factoring in taxes, expenses, and utilization.",
            active_nav="freelance",
            body_html=body,
            priority="0.85",
            json_ld=[self.breadcrumb_schema([("Home", "/"), ("Freelance Rate Calculator", "/freelance-rate/")]), self.faq_schema(faqs)],
        )

    def build_platform_pillar(self, platform: Dict[str, Any]) -> None:
        default_niche = self.niche_map["apparel"]
        niche_cards = []
        for n in self.niches:
            res = compute_unit_economics(platform, n)
            niche_cards.append(f"""<a class="dir-card" href="/calculators/{esc(platform['id'])}/{esc(n['id'])}/">
  <div>
    <h3>{esc(platform['shortName'])} {esc(n['shortName'])} Calculator</h3>
    <p>Avg price {money(res['price'])} · Return rate {pct(n['defaults']['returnRate'], 0)} · Typical GM {esc(n['benchmarks']['typicalGrossMargin'])}</p>
  </div>
  <div class="dir-meta"><span>Net {money(res['net_profit'])} ({pct(res['net_margin'])})</span><span>Open →</span></div>
</a>""")

        fee_notes_html = "".join(f'<li><span class="check-icon">✓</span><span>{esc(note)}</span></li>' for note in platform["feeNotes"])
        leaks_html = "".join(f'<li><span class="check-icon warn-icon">!</span><span>{esc(leak)}</span></li>' for leak in platform["leaks"])
        sample_apparel = compute_unit_economics(platform, default_niche)
        sample_digital = compute_unit_economics(platform, self.niche_map["digital-products"])
        faqs = [
            (
                f"What are {platform['name']} seller fees in 2026?",
                " ".join(platform["feeNotes"]),
            ),
            (
                f"How much profit do you keep on a {money(sample_apparel['price'])} order on {platform['name']}?",
                f"Using standard US apparel benchmarks (COGS {money(sample_apparel['cogs'])}, shipping {money(sample_apparel['shipping_cost'])}, {pct(default_niche['defaults']['returnRate'], 0)} returns, and {money(sample_apparel['ad_spend'])} ad spend), total {platform['shortName']} fees are {money(sample_apparel['total_fees'])} ({pct(sample_apparel['eff_fee'])}), leaving {money(sample_apparel['net_profit'])} net profit per order ({pct(sample_apparel['net_margin'])} margin).",
            ),
            (
                f"Is {platform['name']} good for digital products?",
                f"On a {money(sample_digital['price'])} digital product with $0 COGS and {money(sample_digital['ad_spend'])} CAC, {platform['name']} takes {money(sample_digital['total_fees'])} ({pct(sample_digital['eff_fee'])}) in fees, leaving {money(sample_digital['net_profit'])} ({pct(sample_digital['net_margin'])}) net profit before taxes.",
            ),
        ]

        body = f"""<section class="page-hero">
  <div class="breadcrumbs"><a href="/">Home</a><span>/</span><a href="/calculators/">Calculators</a><span>/</span><span>{esc(platform['shortName'])}</span></div>
  <span class="eyebrow">{esc(platform['badge'])} · 2026 Fee Schedule</span>
  <h1 class="page-title">{esc(platform['name'])} Profit Margin &amp; Fee Calculator</h1>
  <p class="page-subtitle">{esc(platform['summary'])}</p>
</section>

{self.calculator_workbench_html(platform, default_niche)}

<section class="two-col section">
  <div class="card">
    <h2 class="card-title" style="margin-bottom:12px;">{esc(platform['name'])} Fee Structure Summary</h2>
    <ul class="checklist">{fee_notes_html}</ul>
    <div style="margin-top:14px;font-size:12.5px;color:var(--ink-muted);">Source: <a href="{esc(platform['url'])}" target="_blank" rel="noopener">Official {esc(platform['shortName'])} pricing documentation ↗</a> (verified {esc(self.config['lastVerifiedDate'])}).</div>
  </div>
  <div class="card">
    <h2 class="card-title" style="margin-bottom:12px;">Common {esc(platform['shortName'])} Profit Leaks</h2>
    <ul class="checklist">{leaks_html}</ul>
  </div>
</section>

<section class="section">
  <h2 class="section-heading">{esc(platform['shortName'])} Calculators by Product Niche</h2>
  <p class="section-sub">Pre-filled with real industry COGS, shipping, and return-rate benchmarks for faster pricing checks.</p>
  <div class="four-col">{''.join(niche_cards)}</div>
</section>

{self.recommendations_html(platform['id'])}
{self.build_faqs_html(faqs)}"""

        self.render_page(
            rel_path=f"/calculators/{platform['id']}/",
            title=f"{platform['name']} Fee & Profit Margin Calculator (2026) — MarginLens",
            description=f"Free {platform['name']} seller fee, net profit margin, and break-even ROAS calculator with 2026 rates and niche benchmarks.",
            active_nav="dir",
            body_html=body,
            priority="0.85",
            json_ld=[
                self.breadcrumb_schema([("Home", "/"), ("Calculators", "/calculators/"), (platform["shortName"], f"/calculators/{platform['id']}/")]),
                self.faq_schema(faqs),
            ],
            inline_data={
                "platforms": self.platforms,
                "defaultPlatformId": platform["id"],
                "defaultNicheId": "apparel",
            },
        )

    def build_platform_niche_page(self, platform: Dict[str, Any], niche: Dict[str, Any]) -> None:
        res = compute_unit_economics(platform, niche)
        alt_results = sorted(
            [(p, compute_unit_economics(p, niche)) for p in self.platforms],
            key=lambda x: x[1]["net_profit"],
            reverse=True,
        )
        best_p, best_r = alt_results[0]
        savings_vs_best = best_r["net_profit"] - res["net_profit"]
        other_niches = [
            f'<a class="pill-link" href="/calculators/{esc(platform["id"])}/{esc(n["id"])}/">{esc(n["shortName"])}</a>'
            for n in self.niches if n["id"] != niche["id"]
        ]
        other_platforms = [
            f'<a class="pill-link" href="/calculators/{esc(p["id"])}/{esc(niche["id"])}/">{esc(p["shortName"])}</a>'
            for p in self.platforms if p["id"] != platform["id"]
        ]
        checklist_items = "".join(f'<li><span class="check-icon">✓</span><span>{esc(item)}</span></li>' for item in niche["nicheChecklist"])
        leak_items = "".join(f'<li><span class="check-icon warn-icon">!</span><span>{esc(item)}</span></li>' for item in platform["leaks"][:3])

        be_roas_str = f"{res['be_roas']:.2f}×" if math.isfinite(res["be_roas"]) else "unprofitable before ads"
        be_price_str = money(res["be_price"]) if math.isfinite(res["be_price"]) else "N/A"
        compare_insight = (
            f"{platform['name']} is currently the #1 most profitable channel for this exact {niche['shortName'].lower()} benchmark."
            if best_p["id"] == platform["id"]
            else f"Switching this identical SKU to {best_p['name']} yields {money(best_r['net_profit'])}/order (+{money(savings_vs_best)}/order, or {money0(savings_vs_best * res['orders'])}/month before traffic differences)."
        )

        faqs = [
            (
                f"What is a realistic profit margin for selling {niche['shortName'].lower()} on {platform['name']}?",
                f"In the {niche['name']} category, typical gross margins range from {niche['benchmarks']['typicalGrossMargin']} with {niche['benchmarks']['typicalReturnRate']} return rates. At {money(res['price'])} with {money(res['cogs'])} COGS, {platform['name']} fees total {money(res['total_fees'])} ({pct(res['eff_fee'])}), yielding {money(res['net_profit'])} net profit ({pct(res['net_margin'])}) after {money(res['ad_spend'])} ad spend.",
            ),
            (
                f"What break-even ROAS do I need for {niche['shortName'].lower()} on {platform['name']}?",
                f"Under this benchmark ({money(res['gross_revenue'])} collected per order), your Break-Even ROAS is {be_roas_str} and your minimum break-even item price (including current ad spend) is {be_price_str}.",
            ),
            (
                f"How does {platform['shortName']} compare to other platforms for {niche['shortName'].lower()}?",
                compare_insight,
            ),
        ]

        body = f"""<section class="page-hero">
  <div class="breadcrumbs">
    <a href="/">Home</a><span>/</span>
    <a href="/calculators/">Calculators</a><span>/</span>
    <a href="/calculators/{esc(platform['id'])}/">{esc(platform['shortName'])}</a><span>/</span>
    <span>{esc(niche['shortName'])}</span>
  </div>
  <span class="eyebrow">{esc(platform['shortName'])} × {esc(niche['shortName'])} Benchmark</span>
  <h1 class="page-title">{esc(platform['name'])} {esc(niche['name'])} Profit Margin Calculator</h1>
  <p class="page-subtitle">{esc(niche['description'])} Pre-loaded with {esc(platform['shortName'])}'s 2026 fee schedule and {esc(niche['shortName'].lower())} unit economics defaults ({esc(niche['benchmarks']['typicalCogsPct'])} COGS, {esc(niche['benchmarks']['typicalReturnRate'])} returns).</p>
</section>

{self.calculator_workbench_html(platform, niche)}

<section class="section">
  <h2 class="section-heading">{esc(platform['shortName'])} {esc(niche['shortName'])} Benchmark Snapshot</h2>
  <p class="section-sub">{esc(compare_insight)}</p>
  <div class="four-col">
    <div class="stat-card"><div class="stat-label">Typical Gross Margin</div><div class="stat-value" style="font-size:21px;">{esc(niche['benchmarks']['typicalGrossMargin'])}</div><div class="stat-note">COGS: {esc(niche['benchmarks']['typicalCogsPct'])}</div></div>
    <div class="stat-card"><div class="stat-label">Typical Return Rate</div><div class="stat-value" style="font-size:21px;">{esc(niche['benchmarks']['typicalReturnRate'])}</div><div class="stat-note">Modeled loss: {pct(niche['defaults']['returnLossPct'], 0)}/return</div></div>
    <div class="stat-card"><div class="stat-label">Baseline Fees / Order</div><div class="stat-value" style="font-size:21px;color:var(--amber);">{money(res['total_fees'])}</div><div class="stat-note">{pct(res['eff_fee'])} of gross revenue</div></div>
    <div class="stat-card"><div class="stat-label">Break-Even Price</div><div class="stat-value" style="font-size:21px;">{be_price_str}</div><div class="stat-note">BE ROAS: {esc(be_roas_str)}</div></div>
  </div>
</section>

<section class="two-col section">
  <div class="card">
    <h2 class="card-title" style="margin-bottom:12px;">{esc(niche['shortName'])} Margin Protection Checklist</h2>
    <ul class="checklist">{checklist_items}</ul>
  </div>
  <div class="card">
    <h2 class="card-title" style="margin-bottom:12px;">Top {esc(platform['shortName'])} Fee Traps to Watch</h2>
    <p style="font-size:13.5px;color:var(--ink-secondary);margin-top:0;"><strong>Primary niche risk:</strong> {esc(niche['benchmarks']['primaryRisk'])}</p>
    <ul class="checklist">{leak_items}</ul>
  </div>
</section>

{self.recommendations_html(platform['id'])}

<section class="two-col section">
  <div class="card">
    <h3 class="card-title" style="margin-bottom:10px;">More {esc(platform['shortName'])} Niches</h3>
    <div class="hero-pills" style="margin-top:0;">{''.join(other_niches)}</div>
  </div>
  <div class="card">
    <h3 class="card-title" style="margin-bottom:10px;">{esc(niche['shortName'])} on Other Platforms</h3>
    <div class="hero-pills" style="margin-top:0;">{''.join(other_platforms)}</div>
  </div>
</section>

{self.build_faqs_html(faqs)}"""

        self.render_page(
            rel_path=f"/calculators/{platform['id']}/{niche['id']}/",
            title=f"{platform['name']} {niche['shortName']} Profit Margin & Fee Calculator (2026) — MarginLens",
            description=f"Calculate {platform['name']} fees, net profit ({money(res['net_profit'])} benchmark), break-even ROAS ({be_roas_str}), and return impact for {niche['name'].lower()}.",
            active_nav="dir",
            body_html=body,
            priority="0.75",
            json_ld=[
                self.breadcrumb_schema([
                    ("Home", "/"),
                    ("Calculators", "/calculators/"),
                    (platform["shortName"], f"/calculators/{platform['id']}/"),
                    (niche["shortName"], f"/calculators/{platform['id']}/{niche['id']}/"),
                ]),
                self.faq_schema(faqs),
            ],
            inline_data={
                "platforms": self.platforms,
                "defaultPlatformId": platform["id"],
                "defaultNicheId": niche["id"],
            },
        )

    def build_directory(self) -> None:
        pf_opts = '<option value="all">All 8 Platforms</option>' + "".join(
            f'<option value="{esc(p["id"])}">{esc(p["name"])}</option>' for p in self.platforms
        )
        items_html = []
        for p in self.platforms:
            sample = compute_unit_economics(p, self.niche_map["apparel"])
            search_str = f"{p['name']} {p['shortName']} {p['badge']} fee calculator hub"
            items_html.append(f"""<a class="dir-card" href="/calculators/{esc(p['id'])}/" data-dir-item data-platform="{esc(p['id'])}" data-search="{esc(search_str)}">
  <div><span class="badge badge-healthy" style="margin-bottom:6px;">Platform Hub</span><h3>{esc(p['name'])}</h3><p>{esc(p['summary'])}</p></div>
  <div class="dir-meta"><span>Apparel fee {pct(sample['eff_fee'])}</span><span>Open →</span></div>
</a>""")
            for n in self.niches:
                r = compute_unit_economics(p, n)
                ss = f"{p['name']} {p['shortName']} {n['name']} {n['shortName']} profit margin roas fee"
                items_html.append(f"""<a class="dir-card" href="/calculators/{esc(p['id'])}/{esc(n['id'])}/" data-dir-item data-platform="{esc(p['id'])}" data-search="{esc(ss)}">
  <div><span class="badge badge-neutral" style="margin-bottom:6px;">{esc(p['shortName'])}</span><h3>{esc(n['shortName'])}</h3><p>Avg {money(r['price'])} · Return {pct(n['defaults']['returnRate'], 0)} · Fees {money(r['total_fees'])}</p></div>
  <div class="dir-meta"><span>Net {money(r['net_profit'])}</span><span>Open →</span></div>
</a>""")

        body = f"""<section class="page-hero">
  <div class="breadcrumbs"><a href="/">Home</a><span>/</span><span>All Calculators</span></div>
  <span class="eyebrow">8 Platforms × 8 Niches + Pillar Hubs</span>
  <h1 class="page-title">Directory of All 72 Seller Profit Calculators</h1>
  <p class="page-subtitle">Instant pre-configured calculators tailored to each marketplace's 2026 fee schedule and your product category's real COGS and return benchmarks.</p>
</section>

<div class="search-bar">
  <input id="dir-search" type="search" placeholder="Search by platform or niche (e.g., Etsy jewelry, TikTok beauty, Gumroad digital)..." aria-label="Search calculators">
  <select id="dir-platform-filter" style="max-width:240px;height:44px;" aria-label="Filter by platform">{pf_opts}</select>
</div>
<div id="dir-count" style="font-size:13px;color:var(--ink-muted);margin-bottom:16px;">72 calculators shown</div>

<div class="four-col">{''.join(items_html)}</div>"""

        self.render_page(
            rel_path="/calculators/",
            title="All 72 Ecommerce Profit Margin & Fee Calculators — MarginLens",
            description="Browse pre-configured profit margin, fee, and break-even ROAS calculators across Shopify, Etsy, Amazon FBA, TikTok Shop, eBay, WooCommerce, Gumroad, and Stripe.",
            active_nav="dir",
            body_html=body,
            priority="0.85",
            json_ld=[self.breadcrumb_schema([("Home", "/"), ("Calculators", "/calculators/")])],
        )

    def build_trust_pages(self) -> None:
        site = esc(self.config["siteName"])
        email = esc(self.config["contactEmail"])
        date = esc(self.config["lastVerifiedDate"])

        pages = [
            (
                "/about/",
                f"About & Methodology — {self.config['siteName']}",
                "How MarginLens calculates ecommerce fees, return loss, break-even ROAS, and break-even item prices.",
                "About & Calculation Methodology",
                f"""<p>{site} is an independent, free suite of unit economics calculators built to help ecommerce sellers, digital creators, and freelancers make pricing decisions based on real net profit—not vanity gross revenue.</p>
<h2>1. Calculation Methodology</h2>
<ul>
  <li><strong>Gross Revenue Collected</strong> = Item Selling Price + Shipping Charged to Buyer.</li>
  <li><strong>Marketplace &amp; Processing Fees</strong> apply to either item price or gross revenue depending on each platform's published fee rules (for instance, Etsy's 6.5% transaction fee and eBay's Final Value Fee apply to buyer-paid shipping as well).</li>
  <li><strong>Expected Return Loss</strong> = Gross Revenue × Return Rate × Unrecovered Loss % per return, reflecting reverse postage, packaging loss, and unsellable goods.</li>
  <li><strong>Break-Even ROAS</strong> = Gross Revenue ÷ Contribution Margin before ad spend.</li>
  <li><strong>Break-Even Item Price</strong> is solved numerically to &lt; $0.0001 accuracy so capped fees (e.g., Etsy $100 Offsite Ad cap) and tiered brackets (e.g., eBay $7,500 threshold) remain exact.</li>
</ul>
<h2>2. Data Freshness &amp; Verification</h2>
<p>Platform base fee structures were last verified against official published seller fee pages on <strong>{date}</strong>. Because marketplaces periodically adjust rates by category, region, and seller tier, always confirm exact ASIN or category rates in your seller dashboard.</p>
<h2>3. Contact</h2>
<p>Spot a fee change or want a new marketplace added? Email <a href="mailto:{email}">{email}</a>.</p>""",
            ),
            (
                "/privacy/",
                f"Privacy Policy — {self.config['siteName']}",
                "Privacy policy explaining local-only calculator processing, browser storage, and optional advertising cookies.",
                "Privacy Policy",
                f"""<p>Last updated: {date}</p>
<h2>Local-Only Processing</h2>
<p>{site} runs all unit economics calculations directly inside your web browser. Prices, costs, supplier figures, and saved scenarios entered into our tools are <strong>not transmitted to or stored on our servers</strong>. Saved scenarios reside strictly in your browser's <code>localStorage</code> and can be cleared anytime.</p>
<h2>Shareable URLs</h2>
<p>When you click "Copy Share Link," your inputs are encoded in the URL query string locally on your device so you can share them manually. Anyone holding that link can view those numeric parameters.</p>
<h2>Cookies &amp; Third-Party Services</h2>
<p>If advertising partners (such as Google AdSense) are enabled by the site publisher in the future, those partners may use cookies or similar identifiers to serve relevant ads in accordance with applicable privacy laws (including GDPR/CCPA consent where required). External links may also set cookies according to those destination sites' privacy policies.</p>
<h2>Contact</h2>
<p>For privacy inquiries, contact <a href="mailto:{email}">{email}</a>.</p>""",
            ),
            (
                "/terms/",
                f"Terms of Use — {self.config['siteName']}",
                "Terms governing the free use of MarginLens calculators and informational guides.",
                "Terms of Use",
                f"""<p>Last updated: {date}</p>
<p>By accessing {site}, you agree to use these free calculators and reference guides at your own discretion.</p>
<h2>Informational Use Only</h2>
<p>All outputs are estimates provided for educational and business planning purposes. They do not constitute legal, tax, accounting, or financial advice. You remain solely responsible for verifying platform fees, tax obligations, and final pricing before publishing listings or committing ad spend.</p>
<h2>Accuracy &amp; Availability</h2>
<p>We strive to keep marketplace fee templates accurate and updated, but make no warranties of completeness, reliability, or fitness for a particular purpose. Fee schedules change frequently without notice.</p>""",
            ),
            (
                "/disclaimer/",
                f"Fee Accuracy & FTC Affiliate Disclosure — {self.config['siteName']}",
                "Financial estimate disclaimer and transparent FTC affiliate and sponsorship disclosure.",
                "Fee Disclaimer & Affiliate Disclosure",
                f"""<p>Last updated: {date}</p>
<h2>Financial &amp; Fee Estimate Disclaimer</h2>
<p>All calculations generated by {site} represent simplified US baseline models based on publicly published standard seller rates. Actual fees vary by seller subscription tier, country, currency conversion, sales tax handling, dimensional weight, holiday surcharges, category exceptions, and promotional rebates.</p>
<h2>FTC Affiliate &amp; Sponsorship Disclosure</h2>
<p>{site} is free to use and may be supported by display advertising, clearly marked direct sponsorships, and/or affiliate partnerships. When affiliate links are active, clicking a recommendation and signing up for a qualifying service may earn the site owner a referral commission at <strong>no additional cost to you</strong>. Editorial tool recommendations are selected for relevance to ecommerce sellers and never alter calculator math or platform fee rankings.</p>""",
            ),
        ]

        for rel, title, desc, h1, prose in pages:
            body = f"""<section class="page-hero" style="text-align:center;">
  <h1 class="page-title">{esc(h1)}</h1>
</section>
<article class="prose-card">{prose}</article>"""
            self.render_page(rel, title, desc, "", body, priority="0.3")

    def copy_assets(self) -> None:
        assets_out = DIST / "assets"
        if assets_out.exists():
            shutil.rmtree(assets_out)
        shutil.copytree(SRC / "assets", assets_out)

    def write_seo_files(self) -> None:
        # sitemap.xml
        urls = "\n".join(
            f"  <url><loc>{esc(self.site_url + path)}</loc><lastmod>{self.build_date}</lastmod><priority>{prio}</priority></url>"
            for path, prio in self.sitemap_urls
        )
        sitemap = f"""<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
{urls}
</urlset>
"""
        (DIST / "sitemap.xml").write_text(sitemap, encoding="utf-8")

        # robots.txt
        robots = f"User-agent: *\nAllow: /\n\nSitemap: {self.site_url}/sitemap.xml\n"
        (DIST / "robots.txt").write_text(robots, encoding="utf-8")

        # ads.txt
        ad = self.config.get("adsense", {})
        pub = ad.get("publisherId", "ca-pub-XXXXXXXXXXXXXXXX").replace("ca-", "")
        ads_txt = (
            f"google.com, {pub}, DIRECT, f08c47fec0942fa0\n"
            if ad.get("enabled") and "XXXX" not in pub
            else f"# Replace with your real AdSense Publisher ID once approved:\n# google.com, pub-XXXXXXXXXXXXXXXX, DIRECT, f08c47fec0942fa0\n"
        )
        (DIST / "ads.txt").write_text(ads_txt, encoding="utf-8")

    def build(self) -> None:
        if DIST.exists():
            shutil.rmtree(DIST)
        DIST.mkdir(parents=True, exist_ok=True)
        self.copy_assets()
        self.build_home()
        self.build_compare()
        self.build_roas()
        self.build_freelance()
        self.build_directory()
        for platform in self.platforms:
            self.build_platform_pillar(platform)
            for niche in self.niches:
                self.build_platform_niche_page(platform, niche)
        self.build_trust_pages()
        self.write_seo_files()
        print(f"Built MarginLens: {len(self.sitemap_urls)} static HTML pages -> {DIST}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build MarginLens static site.")
    parser.add_argument("--base-path", default="", help="Optional subpath prefix, e.g. /marginlens for GitHub Pages")
    parser.add_argument("--site-url", default=None, help="Override canonical site URL, e.g. https://user.github.io/marginlens")
    args = parser.parse_args()
    SiteBuilder(base_path=args.base_path, site_url=args.site_url).build()

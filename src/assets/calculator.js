/* MarginLens — Client-side Profit, Fee, ROAS & Freelance Rate Engine */
(function () {
  'use strict';

  const BASE = window.__ML_BASE__ || '';

  const fmtUSD = new Intl.NumberFormat('en-US', {
    style: 'currency',
    currency: 'USD',
    minimumFractionDigits: 2,
    maximumFractionDigits: 2
  });

  const fmtUSD0 = new Intl.NumberFormat('en-US', {
    style: 'currency',
    currency: 'USD',
    minimumFractionDigits: 0,
    maximumFractionDigits: 0
  });

  function money(n) {
    if (!Number.isFinite(n)) return '—';
    return fmtUSD.format(n);
  }

  function money0(n) {
    if (!Number.isFinite(n)) return '—';
    return fmtUSD0.format(n);
  }

  function pct(n, digits = 1) {
    if (!Number.isFinite(n)) return '—';
    return n.toFixed(digits) + '%';
  }

  function numVal(el, fallback = 0) {
    if (!el) return fallback;
    const v = parseFloat(el.value);
    return Number.isFinite(v) ? Math.max(0, v) : fallback;
  }

  function setText(id, text) {
    const el = document.getElementById(id);
    if (el) el.textContent = text;
  }

  function escapeHtml(str) {
    return String(str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  // Ad slot layout preview mode via ?adpreview=1
  if (new URLSearchParams(window.location.search).get('adpreview') === '1') {
    document.body.classList.add('ad-preview');
  }

  // Mobile nav toggle
  const navToggle = document.getElementById('nav-toggle');
  const siteNav = document.getElementById('site-nav');
  if (navToggle && siteNav) {
    navToggle.addEventListener('click', () => {
      const open = siteNav.classList.toggle('open');
      navToggle.setAttribute('aria-expanded', String(open));
    });
  }

  // Core fee & unit-economics math (kept 1:1 with build.py)
  function computePlatformFees(platform, nicheId, price, shippingCharged, altOn, secOn) {
    const f = platform.fees;
    const grossRevenue = Math.max(0, price) + Math.max(0, shippingCharged);
    let referralPct = (platform.categoryReferralOverrides && nicheId && platform.categoryReferralOverrides[nicheId] !== undefined)
      ? platform.categoryReferralOverrides[nicheId]
      : f.referralPct;

    let listingFee = f.listingFixed || 0;
    let processingPct = f.processingPct || 0;
    let processingFixed = f.processingFixed || 0;
    let fulfillmentBase = f.fulfillmentFixed || 0;
    let fulfillmentSurchargePct = f.fulfillmentSurchargePct || 0;
    let cappedAddon = 0;
    let flatReplace = null;

    function applyToggle(type, val, fixedVal, capVal) {
      if (!type) return;
      if (type === 'addReferralPct') {
        referralPct += val;
      } else if (type === 'addReferralPctCapped') {
        const base = f.referralAppliesToShipping ? grossRevenue : price;
        const add = base * (val / 100);
        cappedAddon += capVal ? Math.min(add, capVal) : add;
      } else if (type === 'addProcessingPct') {
        processingPct += val;
      } else if (type === 'addProcessingCombo') {
        processingPct += val;
        processingFixed += (fixedVal || 0);
      } else if (type === 'addFulfillmentFixed') {
        fulfillmentBase += val;
      } else if (type === 'replaceWithFlatPct') {
        flatReplace = val;
      }
    }

    if (altOn) applyToggle(f.altToggleType, f.altToggleValue, f.altToggleFixed, f.altToggleCap);
    if (secOn) applyToggle(f.secondaryToggleType, f.secondaryToggleValue, f.secondaryToggleFixed, f.secondaryToggleCap);

    let platformFee = 0;
    let processingFee = 0;

    if (flatReplace !== null) {
      listingFee = 0;
      platformFee = grossRevenue * (flatReplace / 100);
      processingFee = 0;
    } else {
      const refBase = f.referralAppliesToShipping ? grossRevenue : price;
      if (f.referralTierThreshold && refBase > f.referralTierThreshold) {
        platformFee = f.referralTierThreshold * (referralPct / 100)
          + (refBase - f.referralTierThreshold) * ((f.referralTierOverPct || referralPct) / 100);
      } else {
        platformFee = refBase * (referralPct / 100);
      }
      platformFee += refBase > 0 ? (f.referralFixed || 0) : 0;
      platformFee += cappedAddon;

      const procBase = f.processingAppliesToShipping ? grossRevenue : price;
      processingFee = procBase > 0 ? (procBase * (processingPct / 100) + processingFixed) : 0;
    }

    const fulfillmentFee = fulfillmentBase > 0
      ? fulfillmentBase * (1 + fulfillmentSurchargePct / 100)
      : 0;

    return {
      grossRevenue,
      listingFee,
      platformFee,
      processingFee,
      fulfillmentFee,
      totalPlatformFees: listingFee + platformFee + processingFee + fulfillmentFee
    };
  }

  function computeUnitEconomics(platform, params) {
    const {
      nicheId, price, shippingCharged, cogs, packaging, shippingCost,
      returnRate, returnLossPct, adSpend, monthlySubscription, monthlyOrders,
      altOn, secOn
    } = params;

    const fee = computePlatformFees(platform, nicheId, price, shippingCharged, altOn, secOn);
    const grossRevenue = fee.grossRevenue;
    const expectedReturnLoss = grossRevenue * (returnRate / 100) * (returnLossPct / 100);
    const orders = Math.max(1, monthlyOrders);
    const fixedPerOrder = monthlySubscription / orders;
    const productAndShip = cogs + packaging + shippingCost;
    const contributionBeforeAds = grossRevenue - productAndShip - fee.totalPlatformFees - expectedReturnLoss - fixedPerOrder;
    const netProfit = contributionBeforeAds - adSpend;
    const netMarginPct = grossRevenue > 0 ? (netProfit / grossRevenue) * 100 : 0;
    const grossMarginPct = grossRevenue > 0 ? ((grossRevenue - cogs - packaging) / grossRevenue) * 100 : 0;
    const effectiveFeePct = grossRevenue > 0 ? (fee.totalPlatformFees / grossRevenue) * 100 : 0;
    const breakEvenRoas = contributionBeforeAds > 0 ? (grossRevenue / contributionBeforeAds) : Infinity;
    const actualRoas = adSpend > 0 ? (grossRevenue / adSpend) : null;
    const totalOutlay = productAndShip + adSpend + fee.totalPlatformFees;
    const roiPct = totalOutlay > 0 ? (netProfit / totalOutlay) * 100 : 0;

    // Exact break-even item price via binary search (handles caps/tiers/fixed fees)
    let lo = 0;
    let hi = Math.max(1500, price * 8 + 100);
    const profitAt = (p) => {
      const pf = computePlatformFees(platform, nicheId, p, shippingCharged, altOn, secOn);
      const gr = pf.grossRevenue;
      const ret = gr * (returnRate / 100) * (returnLossPct / 100);
      return gr - productAndShip - pf.totalPlatformFees - ret - fixedPerOrder - adSpend;
    };
    let breakEvenPrice = Infinity;
    if (profitAt(hi) >= 0) {
      for (let i = 0; i < 60; i++) {
        const mid = (lo + hi) / 2;
        if (profitAt(mid) >= 0) hi = mid;
        else lo = mid;
      }
      breakEvenPrice = hi;
    }

    return {
      ...fee,
      cogs,
      packaging,
      shippingCost,
      productAndShip,
      expectedReturnLoss,
      fixedPerOrder,
      adSpend,
      contributionBeforeAds,
      netProfit,
      netMarginPct,
      grossMarginPct,
      effectiveFeePct,
      breakEvenRoas,
      actualRoas,
      breakEvenPrice,
      roiPct,
      monthlyRevenue: grossRevenue * orders,
      monthlyProfit: netProfit * orders,
      annualProfit: netProfit * orders * 12,
      monthlyFees: fee.totalPlatformFees * orders + monthlySubscription
    };
  }

  // Expose helper for debugging/verification
  window.MarginLensEngine = { computePlatformFees, computeUnitEconomics };

  // =========================================================================
  // 1. PRIMARY PROFIT CALCULATOR WORKBENCH
  // =========================================================================
  const calcApp = document.getElementById('calculator-app');
  if (calcApp && window.__ML_DATA__) {
    const { platforms, defaultPlatformId, defaultNicheId } = window.__ML_DATA__;
    const platformMap = Object.fromEntries(platforms.map((p) => [p.id, p]));

    const els = {
      platform: document.getElementById('inp-platform'),
      price: document.getElementById('inp-price'),
      shippingCharged: document.getElementById('inp-shipping-charged'),
      cogs: document.getElementById('inp-cogs'),
      packaging: document.getElementById('inp-packaging'),
      shippingCost: document.getElementById('inp-shipping-cost'),
      returnRate: document.getElementById('inp-return-rate'),
      returnLossPct: document.getElementById('inp-return-loss'),
      adSpend: document.getElementById('inp-ad-spend'),
      monthlySub: document.getElementById('inp-monthly-sub'),
      monthlyOrders: document.getElementById('inp-monthly-orders'),
      altToggle: document.getElementById('inp-alt-toggle'),
      secToggle: document.getElementById('inp-sec-toggle'),
      altWrap: document.getElementById('wrap-alt-toggle'),
      secWrap: document.getElementById('wrap-sec-toggle'),
      altLabel: document.getElementById('lbl-alt-toggle'),
      altDesc: document.getElementById('desc-alt-toggle'),
      secLabel: document.getElementById('lbl-sec-toggle'),
      secDesc: document.getElementById('desc-sec-toggle'),
      shipCostLabel: document.getElementById('lbl-shipping-cost')
    };

    let activeNicheId = defaultNicheId || '';

    function getCurrentPlatform() {
      return platformMap[(els.platform && els.platform.value) || defaultPlatformId] || platforms[0];
    }

    function syncPlatformToggles() {
      const p = getCurrentPlatform();
      if (els.altWrap && els.altLabel && els.altDesc) {
        if (p.fees.altToggleLabel) {
          els.altWrap.style.display = 'flex';
          els.altLabel.textContent = p.fees.altToggleLabel;
          els.altDesc.textContent = p.fees.altToggleDescription || '';
        } else {
          els.altWrap.style.display = 'none';
          els.altToggle.checked = false;
        }
      }
      if (els.secWrap && els.secLabel && els.secDesc) {
        if (p.fees.secondaryToggleLabel) {
          els.secWrap.style.display = 'flex';
          els.secLabel.textContent = p.fees.secondaryToggleLabel;
          els.secDesc.textContent = p.fees.secondaryToggleDescription || '';
        } else {
          els.secWrap.style.display = 'none';
          els.secToggle.checked = false;
        }
      }
      if (els.shipCostLabel) {
        els.shipCostLabel.textContent = p.id === 'amazon-fba'
          ? 'Inbound / FBA prep'
          : 'Actual shipping cost';
      }
      const metaBadge = document.getElementById('meta-platform-niche');
      if (metaBadge) {
        const nl = metaBadge.dataset.nicheLabel || '';
        metaBadge.textContent = nl ? `Active: ${p.shortName} · ${nl}` : `Active: ${p.shortName}`;
      }
    }

    function readParams() {
      return {
        nicheId: activeNicheId,
        price: numVal(els.price),
        shippingCharged: numVal(els.shippingCharged),
        cogs: numVal(els.cogs),
        packaging: numVal(els.packaging),
        shippingCost: numVal(els.shippingCost),
        returnRate: Math.min(95, numVal(els.returnRate)),
        returnLossPct: Math.min(100, numVal(els.returnLossPct)),
        adSpend: numVal(els.adSpend),
        monthlySubscription: numVal(els.monthlySub),
        monthlyOrders: Math.max(1, Math.round(numVal(els.monthlyOrders, 1))),
        altOn: Boolean(els.altToggle && els.altToggle.checked),
        secOn: Boolean(els.secToggle && els.secToggle.checked)
      };
    }

    function applyQueryParams() {
      const sp = new URLSearchParams(window.location.search);
      if (sp.get('platform') && platformMap[sp.get('platform')] && els.platform) {
        els.platform.value = sp.get('platform');
      }
      const map = [
        ['price', els.price], ['sc', els.shippingCharged], ['cogs', els.cogs],
        ['pkg', els.packaging], ['ship', els.shippingCost], ['ret', els.returnRate],
        ['retloss', els.returnLossPct], ['ad', els.adSpend], ['sub', els.monthlySub],
        ['orders', els.monthlyOrders]
      ];
      map.forEach(([k, el]) => {
        if (sp.has(k) && el && Number.isFinite(parseFloat(sp.get(k)))) {
          el.value = sp.get(k);
        }
      });
      if (sp.get('alt') === '1' && els.altToggle) els.altToggle.checked = true;
      if (sp.get('sec') === '1' && els.secToggle) els.secToggle.checked = true;
      if (sp.has('niche')) activeNicheId = sp.get('niche');
    }

    function buildShareUrl() {
      const p = getCurrentPlatform();
      const s = readParams();
      const u = new URL(window.location.href.split('?')[0]);
      u.searchParams.set('platform', p.id);
      if (activeNicheId) u.searchParams.set('niche', activeNicheId);
      u.searchParams.set('price', s.price);
      u.searchParams.set('sc', s.shippingCharged);
      u.searchParams.set('cogs', s.cogs);
      u.searchParams.set('pkg', s.packaging);
      u.searchParams.set('ship', s.shippingCost);
      u.searchParams.set('ret', s.returnRate);
      u.searchParams.set('retloss', s.returnLossPct);
      u.searchParams.set('ad', s.adSpend);
      u.searchParams.set('sub', s.monthlySubscription);
      u.searchParams.set('orders', s.monthlyOrders);
      if (s.altOn) u.searchParams.set('alt', '1');
      if (s.secOn) u.searchParams.set('sec', '1');
      return u.toString();
    }

    function renderSensitivityMatrix(platform, params) {
      const wrap = document.getElementById('sensitivity-matrix');
      if (!wrap) return;
      const priceFactors = [0.8, 0.9, 1.0, 1.1, 1.2];
      const baseAd = params.adSpend > 0 ? params.adSpend : Math.max(5, params.price * 0.15);
      const adSteps = params.adSpend > 0
        ? [0, baseAd * 0.6, baseAd, baseAd * 1.4, baseAd * 1.8]
        : [0, baseAd * 0.5, baseAd, baseAd * 1.5, baseAd * 2.0];

      let html = '<table class="matrix-table"><thead><tr><th>Ad Spend / Price</th>';
      priceFactors.forEach((pf) => {
        const label = pf === 1.0 ? `${money(params.price * pf)} (Base)` : money(params.price * pf);
        html += `<th>${label}</th>`;
      });
      html += '</tr></thead><tbody>';

      adSteps.forEach((adVal, rowIdx) => {
        const rowLabel = adVal === 0 ? '$0 (Organic)' : money(adVal);
        html += `<tr><th>${rowLabel}</th>`;
        priceFactors.forEach((pf, colIdx) => {
          const r = computeUnitEconomics(platform, {
            ...params,
            price: params.price * pf,
            adSpend: adVal
          });
          let cls = 'loss';
          if (r.netMarginPct >= 20) cls = 'strong';
          else if (r.netMarginPct >= 10) cls = 'ok';
          else if (r.netProfit >= 0) cls = 'thin';
          const isBase = (colIdx === 2) && (
            (params.adSpend > 0 && rowIdx === 2) || (params.adSpend === 0 && rowIdx === 0)
          );
          html += `<td class="matrix-cell ${cls}${isBase ? ' base' : ''}">${money(r.netProfit)}<br><small style="font-weight:500;opacity:0.85">${pct(r.netMarginPct, 0)}</small></td>`;
        });
        html += '</tr>';
      });
      html += '</tbody></table>';
      wrap.innerHTML = html;
    }

    function renderMiniCompare(params) {
      const tbody = document.getElementById('mini-compare-body');
      if (!tbody) return;
      const current = getCurrentPlatform();
      const rows = platforms.map((pl) => {
        const r = computeUnitEconomics(pl, {
          ...params,
          monthlySubscription: pl.defaultMonthlySubscription,
          altOn: false,
          secOn: false,
          shippingCost: pl.id === 'amazon-fba' && current.id !== 'amazon-fba'
            ? (params.shippingCost > 0 ? Math.min(params.shippingCost, 1.0) : 0)
            : (current.id === 'amazon-fba' && pl.id !== 'amazon-fba' && params.shippingCost > 0 && params.shippingCost <= 1.2
              ? 5.20
              : params.shippingCost)
        });
        return { pl, r };
      }).sort((a, b) => b.r.netProfit - a.r.netProfit);

      tbody.innerHTML = rows.map(({ pl, r }) => {
        const isCurrent = pl.id === current.id;
        return `<tr class="${isCurrent ? 'highlight-row' : ''}">
          <td><a href="${BASE}/calculators/${escapeHtml(pl.id)}/" style="color:var(--ink);font-weight:${isCurrent ? '700' : '500'}">${escapeHtml(pl.shortName)}</a>${isCurrent ? ' <span class="badge badge-neutral" style="padding:1px 6px;font-size:10.5px;">Current</span>' : ''}</td>
          <td class="num">${money(r.totalPlatformFees)}</td>
          <td class="num">${pct(r.effectiveFeePct)}</td>
          <td class="num" style="font-weight:700;color:${r.netProfit >= 0 ? 'var(--brand)' : 'var(--rose)'}">${money(r.netProfit)}</td>
          <td class="num">${pct(r.netMarginPct)}</td>
        </tr>`;
      }).join('');
    }

    let lastResult = null;
    let lastParams = null;

    function update() {
      const p = getCurrentPlatform();
      const params = readParams();
      const r = computeUnitEconomics(p, params);
      lastResult = r;
      lastParams = params;

      const heroEl = document.getElementById('out-net-profit');
      const badgeEl = document.getElementById('out-verdict-badge');
      if (heroEl) {
        heroEl.textContent = money(r.netProfit);
        heroEl.classList.remove('positive', 'negative', 'thin');
        if (r.netProfit < 0) heroEl.classList.add('negative');
        else if (r.netMarginPct < 12) heroEl.classList.add('thin');
        else heroEl.classList.add('positive');
      }
      if (badgeEl) {
        badgeEl.className = 'badge ';
        if (r.netProfit < 0) {
          badgeEl.className += 'badge-loss';
          badgeEl.textContent = 'Losing money per order';
        } else if (r.netMarginPct < 12) {
          badgeEl.className += 'badge-thin';
          badgeEl.textContent = 'Thin margin (<12%)';
        } else if (r.netMarginPct < 25) {
          badgeEl.className += 'badge-healthy';
          badgeEl.textContent = 'Healthy margin';
        } else {
          badgeEl.className += 'badge-strong';
          badgeEl.textContent = 'Strong margin';
        }
      }

      setText('out-profit-sub', `${pct(r.netMarginPct)} net margin on ${money(r.grossRevenue)} collected · ${p.shortName}`);
      setText('out-be-roas', Number.isFinite(r.breakEvenRoas) ? r.breakEvenRoas.toFixed(2) + '×' : 'N/A');
      setText('out-be-roas-hint', r.contributionBeforeAds > 0 ? `Max CPA: ${money(r.contributionBeforeAds)}` : 'Unprofitable even at $0 ads');
      setText('out-be-price', Number.isFinite(r.breakEvenPrice) ? money(r.breakEvenPrice) : '—');
      setText('out-be-price-hint', `Current price: ${money(params.price)}`);
      setText('out-fee-pct', pct(r.effectiveFeePct));
      setText('out-fee-hint', `${money(r.totalPlatformFees)} per order`);
      setText('out-roi', pct(r.roiPct));
      setText('out-roi-hint', r.actualRoas ? `Ad ROAS: ${r.actualRoas.toFixed(2)}×` : 'No paid ad spend');

      // Monthly strip
      setText('out-mo-rev', money0(r.monthlyRevenue));
      setText('out-mo-profit', money0(r.monthlyProfit));
      setText('out-yr-profit', money0(r.annualProfit));
      setText('out-mo-fees', money0(r.monthlyFees));

      // Ledger lines
      setText('led-rev', money(r.grossRevenue));
      setText('led-cogs', '−' + money(r.cogs + r.packaging));
      setText('led-ship', '−' + money(r.shippingCost));
      setText('led-listing', '−' + money(r.listingFee));
      setText('led-platform', '−' + money(r.platformFee));
      setText('led-processing', '−' + money(r.processingFee));
      setText('led-fulfill', '−' + money(r.fulfillmentFee));
      setText('led-returns', '−' + money(r.expectedReturnLoss));
      setText('led-fixed', '−' + money(r.fixedPerOrder));
      setText('led-ads', '−' + money(r.adSpend));
      const ledNet = document.getElementById('led-net');
      if (ledNet) {
        ledNet.textContent = money(r.netProfit);
        ledNet.className = 'ledger-val ' + (r.netProfit >= 0 ? 'pos' : 'neg');
      }

      // Stacked bar
      const base = Math.max(r.grossRevenue, r.productAndShip + r.totalPlatformFees + r.expectedReturnLoss + r.fixedPerOrder + r.adSpend, 0.01);
      const setSeg = (id, val) => {
        const el = document.getElementById(id);
        if (el) el.style.width = `${Math.max(0, (val / base) * 100).toFixed(2)}%`;
      };
      setSeg('seg-cogs', r.cogs + r.packaging);
      setSeg('seg-fulfill', r.shippingCost + r.fulfillmentFee);
      setSeg('seg-fees', r.listingFee + r.platformFee + r.processingFee + r.fixedPerOrder);
      setSeg('seg-returns', r.expectedReturnLoss);
      setSeg('seg-ads', r.adSpend);
      setSeg('seg-profit', Math.max(0, r.netProfit));

      setText('leg-cogs', money(r.cogs + r.packaging));
      setText('leg-fulfill', money(r.shippingCost + r.fulfillmentFee));
      setText('leg-fees', money(r.listingFee + r.platformFee + r.processingFee + r.fixedPerOrder));
      setText('leg-returns', money(r.expectedReturnLoss));
      setText('leg-ads', money(r.adSpend));
      setText('leg-profit', money(Math.max(0, r.netProfit)));

      renderSensitivityMatrix(p, params);
      renderMiniCompare(params);
    }

    // Saved Scenarios (localStorage)
    const STORAGE_KEY = 'marginlens_scenarios_v1';
    function loadScenarios() {
      try {
        return JSON.parse(localStorage.getItem(STORAGE_KEY) || '[]');
      } catch {
        return [];
      }
    }
    function saveScenarios(list) {
      try {
        localStorage.setItem(STORAGE_KEY, JSON.stringify(list.slice(0, 10)));
      } catch { /* ignore quota errors */ }
    }
    function renderScenarios() {
      const container = document.getElementById('scenario-list');
      if (!container) return;
      const list = loadScenarios();
      if (!list.length) {
        container.innerHTML = '<div style="font-size:12.5px;color:var(--ink-muted)">No saved scenarios yet. Save your current SKU to compare later in this browser.</div>';
        return;
      }
      container.innerHTML = list.map((item, idx) => `
        <div class="scenario-item">
          <div class="scenario-item-info">
            <strong>${escapeHtml(item.name)}</strong>
            <span>${escapeHtml(item.platformName)} · Price ${money(item.params.price)} · Net ${money(item.netProfit)} (${pct(item.netMarginPct)})</span>
          </div>
          <div class="scenario-actions">
            <button type="button" class="btn btn-sm" data-load-idx="${idx}">Load</button>
            <button type="button" class="btn btn-sm" data-del-idx="${idx}" aria-label="Delete scenario">✕</button>
          </div>
        </div>
      `).join('');

      container.querySelectorAll('[data-load-idx]').forEach((btn) => {
        btn.addEventListener('click', () => {
          const item = loadScenarios()[Number(btn.dataset.loadIdx)];
          if (!item) return;
          if (els.platform && platformMap[item.platformId]) els.platform.value = item.platformId;
          syncPlatformToggles();
          const pr = item.params;
          els.price.value = pr.price;
          els.shippingCharged.value = pr.shippingCharged;
          els.cogs.value = pr.cogs;
          els.packaging.value = pr.packaging;
          els.shippingCost.value = pr.shippingCost;
          els.returnRate.value = pr.returnRate;
          els.returnLossPct.value = pr.returnLossPct;
          els.adSpend.value = pr.adSpend;
          els.monthlySub.value = pr.monthlySubscription;
          els.monthlyOrders.value = pr.monthlyOrders;
          els.altToggle.checked = Boolean(pr.altOn);
          els.secToggle.checked = Boolean(pr.secOn);
          update();
          showToast(`Loaded "${item.name}".`);
        });
      });

      container.querySelectorAll('[data-del-idx]').forEach((btn) => {
        btn.addEventListener('click', () => {
          const arr = loadScenarios();
          arr.splice(Number(btn.dataset.delIdx), 1);
          saveScenarios(arr);
          renderScenarios();
        });
      });
    }

    function showToast(msg) {
      const t = document.getElementById('action-toast');
      if (!t) return;
      t.textContent = msg;
      window.clearTimeout(t._timer);
      t._timer = window.setTimeout(() => { t.textContent = ''; }, 3200);
    }

    // Bind platform switch
    if (els.platform) {
      els.platform.addEventListener('change', () => {
        const p = getCurrentPlatform();
        if (els.monthlySub) els.monthlySub.value = p.defaultMonthlySubscription;
        if (els.altToggle) els.altToggle.checked = false;
        if (els.secToggle) els.secToggle.checked = false;
        syncPlatformToggles();
        update();
      });
    }

    if (els.altToggle) {
      els.altToggle.addEventListener('change', () => {
        if (els.altToggle.checked && getCurrentPlatform().fees.exclusiveToggles && els.secToggle) {
          els.secToggle.checked = false;
        }
        update();
      });
    }
    if (els.secToggle) {
      els.secToggle.addEventListener('change', () => {
        if (els.secToggle.checked && getCurrentPlatform().fees.exclusiveToggles && els.altToggle) {
          els.altToggle.checked = false;
        }
        update();
      });
    }

    Object.values(els).forEach((el) => {
      if (!el || el === els.platform || el === els.altToggle || el === els.secToggle) return;
      if (el.tagName === 'INPUT' || el.tagName === 'SELECT') {
        el.addEventListener('input', update);
        el.addEventListener('change', update);
      }
    });

    // Actions
    const btnShare = document.getElementById('btn-share');
    if (btnShare) {
      btnShare.addEventListener('click', async () => {
        const url = buildShareUrl();
        try {
          await navigator.clipboard.writeText(url);
          showToast('Shareable calculator link copied to clipboard.');
        } catch {
          prompt('Copy this shareable URL:', url);
        }
      });
    }

    const btnCsv = document.getElementById('btn-csv');
    if (btnCsv) {
      btnCsv.addEventListener('click', () => {
        if (!lastResult || !lastParams) return;
        const p = getCurrentPlatform();
        const r = lastResult;
        const rows = [
          ['Metric', 'Per Order (USD)', `Monthly (${lastParams.monthlyOrders} orders)`],
          ['Platform', p.name, p.name],
          ['Gross Revenue Collected', r.grossRevenue.toFixed(2), r.monthlyRevenue.toFixed(2)],
          ['COGS & Packaging', (-(r.cogs + r.packaging)).toFixed(2), (-(r.cogs + r.packaging) * lastParams.monthlyOrders).toFixed(2)],
          ['Seller Shipping / Inbound', (-r.shippingCost).toFixed(2), (-r.shippingCost * lastParams.monthlyOrders).toFixed(2)],
          ['Listing Fee', (-r.listingFee).toFixed(2), (-r.listingFee * lastParams.monthlyOrders).toFixed(2)],
          ['Platform / Referral Fee', (-r.platformFee).toFixed(2), (-r.platformFee * lastParams.monthlyOrders).toFixed(2)],
          ['Payment Processing Fee', (-r.processingFee).toFixed(2), (-r.processingFee * lastParams.monthlyOrders).toFixed(2)],
          ['Fulfillment Fee (FBA)', (-r.fulfillmentFee).toFixed(2), (-r.fulfillmentFee * lastParams.monthlyOrders).toFixed(2)],
          ['Expected Return Loss', (-r.expectedReturnLoss).toFixed(2), (-r.expectedReturnLoss * lastParams.monthlyOrders).toFixed(2)],
          ['Amortized Subscription', (-r.fixedPerOrder).toFixed(2), (-lastParams.monthlySubscription).toFixed(2)],
          ['Ad Spend / CAC', (-r.adSpend).toFixed(2), (-r.adSpend * lastParams.monthlyOrders).toFixed(2)],
          ['Net Profit', r.netProfit.toFixed(2), r.monthlyProfit.toFixed(2)],
          ['Net Margin %', r.netMarginPct.toFixed(2) + '%', r.netMarginPct.toFixed(2) + '%'],
          ['Break-Even ROAS', Number.isFinite(r.breakEvenRoas) ? r.breakEvenRoas.toFixed(2) + 'x' : 'N/A', ''],
          ['Break-Even Item Price', Number.isFinite(r.breakEvenPrice) ? r.breakEvenPrice.toFixed(2) : 'N/A', '']
        ];
        const csv = rows.map((row) => row.map((v) => `"${String(v).replace(/"/g, '""')}"`).join(',')).join('\n');
        const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' });
        const link = document.createElement('a');
        link.href = URL.createObjectURL(blob);
        link.download = `marginlens-${p.id}-profit-report.csv`;
        document.body.appendChild(link);
        link.click();
        link.remove();
        showToast('Downloaded CSV profit report.');
      });
    }

    const btnPrint = document.getElementById('btn-print');
    if (btnPrint) {
      btnPrint.addEventListener('click', () => window.print());
    }

    const btnSave = document.getElementById('btn-save-scenario');
    if (btnSave) {
      btnSave.addEventListener('click', () => {
        if (!lastResult || !lastParams) return;
        const p = getCurrentPlatform();
        const defaultName = `${p.shortName} · ${money0(lastParams.price)} SKU`;
        const name = (window.prompt('Name this scenario:', defaultName) || '').trim();
        if (!name) return;
        const list = loadScenarios();
        list.unshift({
          name,
          platformId: p.id,
          platformName: p.shortName,
          params: lastParams,
          netProfit: lastResult.netProfit,
          netMarginPct: lastResult.netMarginPct
        });
        saveScenarios(list);
        renderScenarios();
        showToast(`Saved "${name}" locally.`);
      });
    }

    // Boot
    applyQueryParams();
    syncPlatformToggles();
    update();
    renderScenarios();
  }

  // =========================================================================
  // 2. ALL-PLATFORMS COMPARATOR (/compare/)
  // =========================================================================
  const compareApp = document.getElementById('compare-app');
  if (compareApp && window.__ML_DATA__) {
    const { platforms } = window.__ML_DATA__;
    const c = {
      price: document.getElementById('cmp-price'),
      shippingCharged: document.getElementById('cmp-shipping-charged'),
      cogs: document.getElementById('cmp-cogs'),
      packaging: document.getElementById('cmp-packaging'),
      shippingCost: document.getElementById('cmp-shipping-cost'),
      fbaInbound: document.getElementById('cmp-fba-inbound'),
      returnRate: document.getElementById('cmp-return-rate'),
      returnLoss: document.getElementById('cmp-return-loss'),
      adSpend: document.getElementById('cmp-ad-spend'),
      orders: document.getElementById('cmp-orders'),
      includeSubs: document.getElementById('cmp-include-subs')
    };

    function updateCompare() {
      const orders = Math.max(1, Math.round(numVal(c.orders, 1)));
      const includeSubs = Boolean(c.includeSubs && c.includeSubs.checked);
      const base = {
        price: numVal(c.price),
        shippingCharged: numVal(c.shippingCharged),
        cogs: numVal(c.cogs),
        packaging: numVal(c.packaging),
        returnRate: Math.min(95, numVal(c.returnRate)),
        returnLossPct: Math.min(100, numVal(c.returnLoss)),
        adSpend: numVal(c.adSpend),
        monthlyOrders: orders,
        altOn: false,
        secOn: false
      };

      const results = platforms.map((pl) => {
        const res = computeUnitEconomics(pl, {
          ...base,
          shippingCost: pl.id === 'amazon-fba' ? numVal(c.fbaInbound) : numVal(c.shippingCost),
          monthlySubscription: includeSubs ? pl.defaultMonthlySubscription : 0
        });
        return { pl, res };
      }).sort((a, b) => b.res.netProfit - a.res.netProfit);

      const best = results[0];
      const worst = results[results.length - 1];
      const maxAbs = Math.max(1, ...results.map((x) => Math.abs(x.res.netProfit)));

      setText('cmp-best-name', best.pl.shortName);
      setText('cmp-best-profit', `${money(best.res.netProfit)}/order (${pct(best.res.netMarginPct)})`);
      setText('cmp-spread', money(best.res.netProfit - worst.res.netProfit));
      setText('cmp-spread-monthly', `${money0((best.res.netProfit - worst.res.netProfit) * orders)}/mo saved vs ${worst.pl.shortName}`);
      setText('cmp-worst-name', worst.pl.shortName);
      setText('cmp-worst-profit', `${money(worst.res.netProfit)}/order (${pct(worst.res.netMarginPct)})`);

      const tbody = document.getElementById('compare-table-body');
      if (tbody) {
        tbody.innerHTML = results.map(({ pl, res }, idx) => {
          const widthPct = Math.min(100, (Math.abs(res.netProfit) / maxAbs) * 100);
          return `<tr class="${idx === 0 ? 'highlight-row' : ''}">
            <td><strong>#${idx + 1}</strong></td>
            <td>
              <a href="${BASE}/calculators/${escapeHtml(pl.id)}/" style="font-weight:700;color:var(--ink)">${escapeHtml(pl.name)}</a>
              <div style="font-size:11.5px;color:var(--ink-muted)">${escapeHtml(pl.badge)} · Sub: ${includeSubs ? money(pl.defaultMonthlySubscription) + '/mo' : '$0'}</div>
            </td>
            <td class="num">${money(res.totalPlatformFees)}<br><small style="color:var(--ink-muted)">${pct(res.effectiveFeePct)}</small></td>
            <td class="num">${Number.isFinite(res.breakEvenRoas) ? res.breakEvenRoas.toFixed(2) + '×' : 'N/A'}</td>
            <td class="num" style="font-weight:800;color:${res.netProfit >= 0 ? 'var(--brand)' : 'var(--rose)'}">${money(res.netProfit)}<br><small>${pct(res.netMarginPct)}</small></td>
            <td class="num">${money0(res.monthlyProfit)}</td>
            <td><div class="compare-bar-track"><div class="compare-bar-fill${res.netProfit < 0 ? ' neg' : ''}" style="width:${widthPct.toFixed(1)}%"></div></div></td>
          </tr>`;
        }).join('');
      }
    }

    Object.values(c).forEach((el) => {
      if (!el) return;
      el.addEventListener('input', updateCompare);
      el.addEventListener('change', updateCompare);
    });
    updateCompare();
  }

  // =========================================================================
  // 3. BREAK-EVEN ROAS & PAID MEDIA FUNNEL PLANNER (/roas/)
  // =========================================================================
  const roasApp = document.getElementById('roas-app');
  if (roasApp) {
    const rEls = {
      aov: document.getElementById('roas-aov'),
      cogs: document.getElementById('roas-cogs'),
      ship: document.getElementById('roas-ship'),
      feePct: document.getElementById('roas-fee-pct'),
      feeFix: document.getElementById('roas-fee-fix'),
      targetMargin: document.getElementById('roas-target-margin'),
      budget: document.getElementById('roas-budget'),
      cpm: document.getElementById('roas-cpm'),
      ctr: document.getElementById('roas-ctr'),
      cvr: document.getElementById('roas-cvr')
    };

    function updateRoas() {
      const aov = numVal(rEls.aov);
      const cogs = numVal(rEls.cogs);
      const ship = numVal(rEls.ship);
      const feePct = numVal(rEls.feePct);
      const feeFix = numVal(rEls.feeFix);
      const targetMarginPct = Math.min(80, numVal(rEls.targetMargin));
      const budget = numVal(rEls.budget);
      const cpm = Math.max(0.5, numVal(rEls.cpm, 15));
      const ctr = Math.max(0.05, numVal(rEls.ctr, 1.5));
      const cvr = Math.max(0.05, numVal(rEls.cvr, 2.5));

      const fees = aov * (feePct / 100) + feeFix;
      const contrib = aov - cogs - ship - fees;
      const contribPct = aov > 0 ? (contrib / aov) * 100 : 0;
      const beRoas = contrib > 0 ? aov / contrib : Infinity;
      const targetProfit = aov * (targetMarginPct / 100);
      const targetCpa = contrib - targetProfit;
      const targetRoas = targetCpa > 0 ? aov / targetCpa : Infinity;

      // Funnel simulation
      const impressions = (budget / cpm) * 1000;
      const clicks = impressions * (ctr / 100);
      const cpc = clicks > 0 ? budget / clicks : 0;
      const orders = clicks * (cvr / 100);
      const projRev = orders * aov;
      const projCpa = orders > 0 ? budget / orders : Infinity;
      const projRoas = budget > 0 ? projRev / budget : 0;
      const projProfit = orders * contrib - budget;

      setText('out-roas-be', Number.isFinite(beRoas) ? beRoas.toFixed(2) + '×' : 'N/A');
      setText('out-roas-be-cpa', `Max CPA: ${money(Math.max(0, contrib))}`);
      setText('out-roas-target', Number.isFinite(targetRoas) ? targetRoas.toFixed(2) + '×' : 'Unachievable');
      setText('out-roas-target-cpa', targetCpa > 0 ? `Target CPA: ${money(targetCpa)}` : 'Margin exceeds unit contribution');
      setText('out-roas-contrib', `${money(contrib)} (${pct(contribPct)})`);
      setText('out-roas-cpc', money(cpc));
      setText('out-roas-orders', Math.round(orders).toLocaleString());
      setText('out-roas-cpa-proj', Number.isFinite(projCpa) ? `Est. CPA: ${money(projCpa)}` : '—');
      setText('out-roas-sim', projRoas.toFixed(2) + '×');
      const profitEl = document.getElementById('out-roas-profit');
      if (profitEl) {
        profitEl.textContent = money0(projProfit);
        profitEl.className = 'hero-profit ' + (projProfit >= 0 ? 'positive' : 'negative');
      }
      setText('out-roas-profit-sub', `On ${money0(budget)} ad spend · Est. revenue ${money0(projRev)}`);
    }

    Object.values(rEls).forEach((el) => {
      if (!el) return;
      el.addEventListener('input', updateRoas);
      el.addEventListener('change', updateRoas);
    });
    updateRoas();
  }

  // =========================================================================
  // 4. FREELANCE & AGENCY RATE CALCULATOR (/freelance-rate/)
  // =========================================================================
  const frApp = document.getElementById('freelance-app');
  if (frApp) {
    const fEls = {
      income: document.getElementById('fr-income'),
      expenses: document.getElementById('fr-expenses'),
      taxRate: document.getElementById('fr-tax'),
      weeks: document.getElementById('fr-weeks'),
      hoursPerWeek: document.getElementById('fr-hours'),
      utilization: document.getElementById('fr-util'),
      margin: document.getElementById('fr-margin'),
      projectHours: document.getElementById('fr-proj-hours')
    };

    function updateFr() {
      const income = numVal(fEls.income);
      const expenses = numVal(fEls.expenses);
      const taxRate = Math.min(60, numVal(fEls.taxRate));
      const weeks = Math.max(1, Math.min(52, numVal(fEls.weeks, 48)));
      const hoursPerWeek = Math.max(1, numVal(fEls.hoursPerWeek, 40));
      const util = Math.max(10, Math.min(100, numVal(fEls.utilization, 65)));
      const margin = Math.min(60, numVal(fEls.margin, 15));
      const projHours = numVal(fEls.projectHours, 20);

      const preTaxNeeded = income / Math.max(0.1, (1 - taxRate / 100));
      const requiredGross = (preTaxNeeded + expenses) / Math.max(0.2, (1 - margin / 100));
      const billableHours = weeks * hoursPerWeek * (util / 100);
      const minHourly = billableHours > 0 ? requiredGross / billableHours : 0;
      const retainerMonthly = requiredGross / 12;
      const dayRate = minHourly * 8;
      const projQuote = minHourly * projHours;

      setText('out-fr-hourly', money0(minHourly));
      setText('out-fr-sub', `To net ${money0(income)}/yr after ${taxRate}% tax, ${money0(expenses)}/yr overhead & ${margin}% profit buffer`);
      setText('out-fr-day', money0(dayRate));
      setText('out-fr-billable', `${Math.round(billableHours).toLocaleString()} hrs/yr`);
      setText('out-fr-gross', money0(requiredGross));
      setText('out-fr-monthly', money0(retainerMonthly));
      setText('out-fr-proj', money0(projQuote));
      setText('out-fr-proj-range', `${money0(projQuote * 1.15)} – ${money0(projQuote * 1.3)} with scope buffer`);
    }

    Object.values(fEls).forEach((el) => {
      if (!el) return;
      el.addEventListener('input', updateFr);
      el.addEventListener('change', updateFr);
    });
    updateFr();
  }

  // =========================================================================
  // 5. PROGRAMMATIC DIRECTORY SEARCH (/calculators/)
  // =========================================================================
  const dirSearch = document.getElementById('dir-search');
  if (dirSearch) {
    const filterSelect = document.getElementById('dir-platform-filter');
    const items = Array.from(document.querySelectorAll('[data-dir-item]'));
    const countEl = document.getElementById('dir-count');

    function filterDir() {
      const q = dirSearch.value.trim().toLowerCase();
      const pf = filterSelect ? filterSelect.value : 'all';
      let shown = 0;
      items.forEach((el) => {
        const hay = (el.dataset.search || '').toLowerCase();
        const matchQ = !q || hay.includes(q);
        const matchP = pf === 'all' || el.dataset.platform === pf;
        const vis = matchQ && matchP;
        el.style.display = vis ? '' : 'none';
        if (vis) shown++;
      });
      if (countEl) countEl.textContent = `${shown} calculators shown`;
    }
    dirSearch.addEventListener('input', filterDir);
    if (filterSelect) filterSelect.addEventListener('change', filterDir);
  }
})();

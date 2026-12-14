/* MahaBus EV Transition Layer (2026-2045)
 * Real-time unit-economics simulation across all 3,884 Maharashtra bus routes.
 * Recomputes Diesel vs. EV TCO, payback, range fit, and 12-year cashflows live
 * as users adjust CapEx, range, tariff, governance friction, and Indian tradeoffs.
 */
(function () {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s || '').replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  }[c]));

  const REGIONS = {
    all: { minLat: 15.4, maxLat: 22.3, minLon: 72.3, maxLon: 80.9 },
    mmr_pune: { minLat: 18.2, maxLat: 19.6, minLon: 72.65, maxLon: 74.35 },
    ghats: { minLat: 15.7, maxLat: 20.1, minLon: 72.8, maxLon: 74.45 },
    konkan: { minLat: 15.5, maxLat: 19.6, minLon: 72.6, maxLon: 74.1 },
    marathwada: { minLat: 17.5, maxLat: 20.6, minLon: 74.5, maxLon: 78.2 },
    vidarbha: { minLat: 18.7, maxLat: 21.8, minLon: 76.2, maxLon: 80.8 },
  };

  // Phase year windows (start..end inclusive) for smooth 2026->2045 illumination
  const PHASE_WINDOWS = {
    1: [2026, 2029],
    2: [2030, 2034],
    3: [2035, 2039],
    4: [2040, 2045],
  };

  const LIFE_YEARS = 12;
  const OP_DAYS = 320;
  const DIESEL_CAPEX_LAKH = 48.0; // Locally manufactured Tata/Ashok Leyland 12m diesel

  // Suggested EV CapEx glide path by year (₹ Lakh)
  function defaultCapexForYear(yr) {
    if (yr <= 2026) return 135;
    if (yr <= 2030) return Math.round(135 - (yr - 2026) * 9.75); // 135 -> 96
    if (yr <= 2035) return Math.round(96 - (yr - 2030) * 3.6);   // 96 -> 78
    if (yr <= 2040) return Math.round(78 - (yr - 2035) * 2.0);   // 78 -> 68
    return 65;
  }

  const state = {
    web: null,
    ev: null,
    routes: [],
    stops: [],
    shapes: [],
    outline: [],
    evRows: [],
    swapHubs: [],
    computed: [],     // live recomputed metrics per route index
    filtered: [],
    pageLimit: 70,

    // Timeline & Filters
    year: 2030,
    playingYear: false,
    phaseFilter: 0,   // 0=All, 1..4
    msrtcOnly: false,
    ghatOnly: false,
    showSwapHubs: true,
    viableOnly: false,
    query: '',
    sortBy: 'score',
    theme: 'dark',

    // Interactive Unit-Economics Parameters
    params: {
      evCapexLakh: 96,    // ₹ Lakh for standard 300 km 12m LFP bus
      rangeKm: 300,       // usable baseline range
      dieselPrice: 92,    // ₹ / L
      tariff: 5.4,        // ₹ / kWh depot electricity
      frictionPct: 5,     // governance / procurement overhead %
      solar: true,        // daytime solar charging (09:00-17:00)
      swap: false,        // battery swapping / BaaS
      chai: true,         // 20-min refreshment halt + 190 kWh rural pack
      secondLife: true,   // 2nd-life cascaded trunk packs for rural P3
      ghatRegen: true,    // Western Ghats regenerative braking & wear savings
      gccSupport: false,  // PM-eBus Sewa / GCC ₹24/km central assistance
    },

    // Selection & Viewport
    selectedRouteIdx: null,
    selectedHubIdx: null,
    cam: { cx: 76.5, cy: 19.0, zoom: 1.0 },
    drag: null,
    pulsePhase: 0,
  };

  // Projection
  const COS_LAT = Math.cos(19.0 * Math.PI / 180);
  const canvas = $('mapCanvas');
  const ctx = canvas.getContext('2d');
  let W = 800, H = 600, DPR = 1;

  function baseScale() {
    return Math.min((W - 40) / (8.8 * COS_LAT), (H - 80) / 7.2);
  }
  function project(lat, lon) {
    const s = baseScale() * state.cam.zoom;
    return [
      W * 0.5 + (lon - state.cam.cx) * COS_LAT * s,
      H * 0.5 - (lat - state.cam.cy) * s,
    ];
  }
  function fitBox(box) {
    state.cam.cx = (box.minLon + box.maxLon) / 2;
    state.cam.cy = (box.minLat + box.maxLat) / 2;
    const spanX = Math.max(0.25, (box.maxLon - box.minLon) * COS_LAT);
    const spanY = Math.max(0.25, box.maxLat - box.minLat);
    const targetScale = Math.min((W - 90) / spanX, (H - 120) / spanY);
    state.cam.zoom = Math.max(0.7, Math.min(24, targetScale / baseScale()));
  }
  function resizeCanvas() {
    const rect = $('mapStage').getBoundingClientRect();
    DPR = Math.min(2, window.devicePixelRatio || 1);
    W = Math.max(200, Math.floor(rect.width));
    H = Math.max(200, Math.floor(rect.height));
    canvas.width = W * DPR;
    canvas.height = H * DPR;
    ctx.setTransform(DPR, 0, 0, DPR, 0, 0);
  }

  // Assign an exact target rollout year (2026..2045) for each route based on phase + score
  function assignRolloutYears() {
    const byPhase = { 1: [], 2: [], 3: [], 4: [] };
    for (let i = 0; i < state.evRows.length; i++) {
      byPhase[state.evRows[i].p].push(i);
    }
    for (const p of [1, 2, 3, 4]) {
      const idxs = byPhase[p];
      idxs.sort((a, b) => state.evRows[b].sc - state.evRows[a].sc);
      const [y0, y1] = PHASE_WINDOWS[p];
      const span = y1 - y0 + 1;
      for (let k = 0; k < idxs.length; k++) {
        const frac = idxs.length > 1 ? k / idxs.length : 0;
        const yr = Math.min(y1, y0 + Math.floor(frac * span));
        state.evRows[idxs[k]]._yr = yr;
      }
    }
  }

  // Dynamic TCO & Feasibility Recalculation across ALL 3,884 routes
  function recomputeAll() {
    const p = state.params;
    const fric = 1.0 + p.frictionPct / 100.0;
    const effTariff = p.solar ? Math.max(3.6, p.tariff * 0.80) : p.tariff;
    const curYear = state.year;

    const comp = new Array(state.routes.length);
    for (let i = 0; i < state.routes.length; i++) {
      const r = state.routes[i];
      const er = state.evRows[i];
      const isGhat = er.g === 1;
      const isMuni = r.o === 'BEST' || r.o === 'TMT' || r.o === 'PMPML' || r.o === 'MBMT' || r.o === 'CHALO';
      const dk = er.dk;
      const kbd = er.kbd;
      const buses = er.b;
      const lifeKm = kbd * OP_DAYS * LIFE_YEARS;

      // Diesel unit economics (MSRTC baseline)
      const dieselKmpl = isGhat ? 3.3 : 4.0;
      const dFuel = p.dieselPrice / dieselKmpl;
      const dMaint = isGhat ? 11.8 : 9.6;
      const dCapex = (DIESEL_CAPEX_LAKH * 1e5) / lifeKm;
      const dTco = dFuel + dMaint + dCapex;

      // EV effective range with tradeoffs
      let effRange = p.rangeKm;
      if (p.chai) effRange += 75;
      if (p.swap) effRange += 190;
      const rangeOk = isMuni || dk <= effRange;

      // EV CapEx per bus (₹ Lakh)
      let busCapexLakh = p.evCapexLakh;
      let baasKm = 0;
      let strategy = 'Direct 300 km LFP';

      if (isMuni) {
        busCapexLakh = p.evCapexLakh * 0.92;
        strategy = p.gccSupport ? 'Urban GCC (PM-eBus Sewa ₹24/km)' : 'Urban Depot-Return LFP';
      } else if (er.p === 3) {
        if (p.secondLife) {
          busCapexLakh = p.evCapexLakh * 0.68;
          strategy = p.chai ? '2nd-Life Cascaded Pack + 20m Halt' : '2nd-Life Cascaded Trunk Pack';
        } else if (p.chai) {
          busCapexLakh = p.evCapexLakh * 0.78;
          strategy = '190 kWh Rural Pack + 20m Chai-Stop';
        } else {
          strategy = 'Standard LFP (Low-Utilization)';
        }
      } else if (er.p === 4) {
        if (p.swap) {
          strategy = 'Divisional BaaS 6-min Swap Corridor';
        } else {
          busCapexLakh = p.evCapexLakh * 1.18;
          strategy = 'Long-Haul High-Capacity LMFP';
        }
      } else if (isGhat) {
        strategy = p.ghatRegen ? `Ghat Regen Express (${er.gn})` : `Hill Corridor (${er.gn})`;
      } else if (er.pm) {
        strategy = 'High-Predictability Trunk (e-Shivneri Class)';
      }

      if (p.swap && !isMuni) {
        // Decouple battery pack (~34% of vehicle CapEx) into BaaS swap fee
        busCapexLakh = busCapexLakh * 0.66;
        baasKm = 4.4 * fric;
        if (er.p === 3) strategy = 'Rural BaaS Swap (Low CapEx)';
        else if (er.p === 1 || er.p === 2) strategy = 'Trunk + BaaS Battery Decoupling';
      }

      // Apply governance / procurement friction to EV CapEx & ops
      const adjEvCapexLakh = busCapexLakh * fric;
      const evKwhKm = isGhat
        ? (p.ghatRegen ? 1.15 * 0.82 : 1.24)
        : (isMuni ? 1.05 : 1.12);
      const eEnergy = evKwhKm * effTariff;
      const eMaint = (isGhat && p.ghatRegen ? 4.4 : 4.8) * (1 + (p.frictionPct * 0.005));

      let gccCredit = 0;
      if (p.gccSupport && (isMuni || er.p === 1)) {
        // Central ₹24/km covers a share of urban/eligible GCC viability gap (net capex/opex relief ~₹9/km on eligible routes)
        gccCredit = isMuni ? 10.5 : 4.5;
      }

      const eCapexKm = Math.max(0, (adjEvCapexLakh * 1e5) / lifeKm + baasKm - gccCredit);
      const eTco = eEnergy + eMaint + eCapexKm;
      const netSaveKm = dTco - eTco;
      const opexSaveKm = (dFuel + dMaint) - (eEnergy + eMaint + baasKm - gccCredit);
      const capexDiffRs = Math.max(0, (adjEvCapexLakh - DIESEL_CAPEX_LAKH) * 1e5);
      const annOpexSaveBus = opexSaveKm * kbd * OP_DAYS;
      const paybackYrs = capexDiffRs <= 0
        ? 0.5
        : (annOpexSaveBus > 0 ? Math.min(25, capexDiffRs / annOpexSaveBus) : 25);

      const dailyRouteKm = r.n > 0 ? r.n * dk : buses * kbd;
      const electrifiedNow = er._yr <= curYear;

      comp[i] = {
        idx: i,
        dFuel, dMaint, dCapex, dTco,
        eEnergy, eMaint, eCapexKm, eTco,
        netSaveKm, opexSaveKm, paybackYrs,
        adjEvCapexLakh,
        rangeOk,
        electrifiedNow,
        dailyRouteKm,
        strategy,
        dieselKmpl,
      };
    }
    state.computed = comp;
    applyFilters();
    updateDashboardMetrics();
    renderMap();
  }

  function activeScopeIndices() {
    const out = [];
    const ph = state.phaseFilter;
    const msrtc = state.msrtcOnly;
    const ghat = state.ghatOnly;
    const hubIdx = state.selectedHubIdx;

    for (let i = 0; i < state.routes.length; i++) {
      const r = state.routes[i];
      const er = state.evRows[i];
      if (msrtc && r.o !== 'MSRTC') continue;
      if (ghat && er.g !== 1) continue;
      if (ph !== 0 && er.p !== ph) continue;
      if (hubIdx !== null && r.fi !== hubIdx && r.ti !== hubIdx) continue;
      out.push(i);
    }
    return out;
  }

  function applyFilters() {
    const scope = activeScopeIndices();
    const tokens = state.query.trim().toLowerCase().split(/\s+/).filter(Boolean);
    const viableOnly = state.viableOnly;
    const out = [];

    for (let k = 0; k < scope.length; k++) {
      const i = scope[k];
      const r = state.routes[i];
      const c = state.computed[i];
      if (viableOnly && c.netSaveKm <= 0) continue;
      if (tokens.length) {
        const hay = r._hay;
        let ok = true;
        for (let t = 0; t < tokens.length; t++) {
          if (!hay.includes(tokens[t])) { ok = false; break; }
        }
        if (!ok) continue;
      }
      out.push(i);
    }

    const s = state.sortBy;
    out.sort((a, b) => {
      const ea = state.evRows[a], eb = state.evRows[b];
      const ca = state.computed[a], cb = state.computed[b];
      if (s === 'payback') return ca.paybackYrs - cb.paybackYrs || eb.sc - ea.sc;
      if (s === 'save') return cb.netSaveKm - ca.netSaveKm;
      if (s === 'buses') return eb.b - ea.b || cb.netSaveKm - ca.netSaveKm;
      if (s === 'dist') return eb.dk - ea.dk;
      if (s === 'ghat') return (eb.g - ea.g) || (eb.sc - ea.sc);
      return (eb.sc - ea.sc) || (cb.netSaveKm - ca.netSaveKm);
    });

    state.filtered = out;
    state.pageLimit = 70;
    renderRouteList();
    if (state.selectedRouteIdx !== null) renderDossier(state.selectedRouteIdx);
    updateSelectionBanner();
  }

  function updateDashboardMetrics() {
    const scope = activeScopeIndices();
    let totalRoutes = scope.length;
    let totalBuses = 0;
    let elecRoutes = 0, elecBuses = 0, elecDailyKm = 0;
    let rangeFit = 0, msrtcFit = 0, msrtcTot = 0;

    // Weighted averages over electrified (or all in scope if 0 electrified)
    let wKm = 0, sumDTco = 0, sumETco = 0, sumDFuel = 0, sumDMaint = 0, sumDCapex = 0;
    let sumEEnergy = 0, sumEMaint = 0, sumECapex = 0;
    let annNetSaveRs = 0, annOpexSaveRs = 0;
    let sumPaybackBuses = 0, sumEvCapexBuses = 0, elecDieselL = 0;

    const phaseTotBuses = [0, 0, 0, 0, 0];
    const phaseElecBuses = [0, 0, 0, 0, 0];

    for (let k = 0; k < scope.length; k++) {
      const i = scope[k];
      const r = state.routes[i];
      const er = state.evRows[i];
      const c = state.computed[i];

      totalBuses += er.b;
      phaseTotBuses[er.p] += er.b;
      if (c.rangeOk) rangeFit++;
      if (r.o === 'MSRTC') {
        msrtcTot++;
        if (c.rangeOk) msrtcFit++;
      }

      if (c.electrifiedNow) {
        elecRoutes++;
        elecBuses += er.b;
        phaseElecBuses[er.p] += er.b;
        elecDailyKm += c.dailyRouteKm;

        const annKm = c.dailyRouteKm * OP_DAYS;
        wKm += annKm;
        sumDTco += c.dTco * annKm;
        sumETco += c.eTco * annKm;
        sumDFuel += c.dFuel * annKm;
        sumDMaint += c.dMaint * annKm;
        sumDCapex += c.dCapex * annKm;
        sumEEnergy += c.eEnergy * annKm;
        sumEMaint += c.eMaint * annKm;
        sumECapex += c.eCapexKm * annKm;

        annNetSaveRs += c.netSaveKm * annKm;
        annOpexSaveRs += c.opexSaveKm * annKm;
        sumPaybackBuses += c.paybackYrs * er.b;
        sumEvCapexBuses += c.adjEvCapexLakh * er.b;
        elecDieselL += annKm / c.dieselKmpl;
      }
    }

    const avgDTco = wKm > 0 ? sumDTco / wKm : 0;
    const avgETco = wKm > 0 ? sumETco / wKm : 0;
    const avgSaveKm = avgDTco - avgETco;
    const avgPayback = elecBuses > 0 ? sumPaybackBuses / elecBuses : 0;
    const avgEvCapex = elecBuses > 0 ? sumEvCapexBuses / elecBuses : state.params.evCapexLakh;
    const capexGap = avgEvCapex - DIESEL_CAPEX_LAKH;
    const fleetPct = totalBuses > 0 ? (100 * elecBuses / totalBuses) : 0;

    // Side-effect diesel & CO2 (net ~65% CO2 avoidance on India grid, ~85% with daytime solar)
    const dieselML = elecDieselL / 1e6;
    const co2Factor = state.params.solar ? 0.82 : 0.62;
    const co2Kt = (elecDieselL * 2.68 * co2Factor) / 1e6;

    // Update KPI Ribbon
    $('kElecLbl').textContent = `Electrified by ${state.year}`;
    $('kElec').textContent = `${elecBuses.toLocaleString()} buses`;
    $('kElecSub').textContent = `${elecRoutes.toLocaleString()}/${totalRoutes.toLocaleString()} routes · ${fleetPct.toFixed(1)}% of fleet`;

    $('kTco').textContent = `₹${avgETco.toFixed(1)} vs ₹${avgDTco.toFixed(1)}/km`;
    $('kTcoSub').textContent = avgSaveKm >= 0
      ? `EV saves ₹${avgSaveKm.toFixed(1)}/km net (incl. CapEx)`
      : `EV costs +₹${Math.abs(avgSaveKm).toFixed(1)}/km net`;

    const annNetCr = annNetSaveRs / 1e7;
    const annOpexCr = annOpexSaveRs / 1e7;
    $('kSave').textContent = `${annNetCr >= 0 ? '+' : ''}₹${Math.round(annNetCr).toLocaleString()} Cr/yr`;
    $('kSave').className = `kv ${annNetCr >= 0 ? 'good' : ''}`;
    $('kSaveSub').textContent = `Raw fuel+maint OpEx: ₹${Math.round(annOpexCr).toLocaleString()} Cr/yr`;

    $('kPayback').textContent = `${capexGap >= 0 ? '+' : ''}₹${capexGap.toFixed(0)}L · ${avgPayback.toFixed(1)} yrs`;
    $('kPaybackSub').textContent = `EV ₹${avgEvCapex.toFixed(0)}L vs Local Diesel ₹${DIESEL_CAPEX_LAKH}L`;

    const effRangeDisplay = state.params.rangeKm + (state.params.chai ? 75 : 0) + (state.params.swap ? 190 : 0);
    const rangePct = totalRoutes > 0 ? (100 * rangeFit / totalRoutes) : 0;
    const msrtcPct = msrtcTot > 0 ? (100 * msrtcFit / msrtcTot) : 0;
    $('kRangeLbl').textContent = `Range Fit (${effRangeDisplay} km eff.)`;
    $('kRange').textContent = `${rangeFit.toLocaleString()} (${rangePct.toFixed(1)}%)`;
    $('kRangeSub').textContent = `MSRTC: ${msrtcPct.toFixed(1)}% · base ${state.params.rangeKm} km`;

    $('kSide').textContent = `${dieselML.toFixed(1)}M L/yr`;
    $('kSideSub').textContent = `~${Math.round(co2Kt).toLocaleString()} kt CO2/yr (secondary side effect)`;

    // Update Control Hints
    $('capexGapTag').textContent = `Gap: ${capexGap >= 0 ? '+' : ''}₹${(state.params.evCapexLakh - DIESEL_CAPEX_LAKH).toFixed(0)}L`;
    $('rangeFitHint').textContent = `${rangePct.toFixed(1)}% fit (${effRangeDisplay} km eff.)`;
    $('dieselFuelHint').textContent = `₹${(state.params.dieselPrice / 4.0).toFixed(1)}/km fuel (₹${(state.params.dieselPrice / 3.3).toFixed(1)} Ghat)`;

    // Update Phase Progress Dock
    $('dockYearPct').textContent = `${fleetPct.toFixed(0)}% by ${state.year}`;
    const pColors = ['', 'var(--p1)', 'var(--p2)', 'var(--p3)', 'var(--p4)'];
    const pLabels = ['', 'P1 26–29', 'P2 30–34', 'P3 35–39', 'P4 40–45'];
    $('phaseBars').innerHTML = [1, 2, 3, 4].map((p) => {
      const pct = phaseTotBuses[p] > 0 ? Math.round(100 * phaseElecBuses[p] / phaseTotBuses[p]) : 0;
      const active = state.phaseFilter === p ? ' active' : '';
      return `<div class="ph-col${active}" data-dock-phase="${p}" title="${pLabels[p]}: ${phaseElecBuses[p].toLocaleString()}/${phaseTotBuses[p].toLocaleString()} buses electrified (${pct}%)">
        <div class="ph-track"><div class="ph-fill" style="height:${pct}%;background:${pColors[p]}"></div></div>
        <span class="ph-lbl">${pLabels[p].split(' ')[0]}</span>
      </div>`;
    }).join('');
    $('phaseBars').querySelectorAll('[data-dock-phase]').forEach((el) => {
      el.onclick = () => {
        const p = Number(el.dataset.dockPhase);
        state.phaseFilter = state.phaseFilter === p ? 0 : p;
        syncPhaseChips();
        applyFilters();
        updateDashboardMetrics();
        renderMap();
      };
    });

    // Update TCO Stack Bars
    if (wKm > 0) {
      const dF = sumDFuel / wKm, dM = sumDMaint / wKm, dC = sumDCapex / wKm;
      const eE = sumEEnergy / wKm, eM = sumEMaint / wKm, eC = sumECapex / wKm;
      const maxBar = Math.max(dF + dM + dC, eE + eM + eC, 1);
      $('tcoDeltaTag').textContent = avgSaveKm >= 0
        ? `EV −₹${avgSaveKm.toFixed(1)}/km`
        : `EV +₹${Math.abs(avgSaveKm).toFixed(1)}/km`;
      $('tcoStack').innerHTML = `
        <div class="stack-row">
          <div class="stack-head"><span>Local Diesel Bus</span><b class="mono">₹${(dF + dM + dC).toFixed(1)}/km</b></div>
          <div class="stack-bar">
            <div class="stack-seg" style="width:${(100 * dF / maxBar).toFixed(1)}%;background:#F59E0B" title="Diesel Fuel: ₹${dF.toFixed(1)}/km"></div>
            <div class="stack-seg" style="width:${(100 * dM / maxBar).toFixed(1)}%;background:#818CF8" title="Maintenance: ₹${dM.toFixed(1)}/km"></div>
            <div class="stack-seg" style="width:${(100 * dC / maxBar).toFixed(1)}%;background:#64748B" title="CapEx: ₹${dC.toFixed(1)}/km"></div>
          </div>
          <div class="ctrl-hint"><span>Fuel ₹${dF.toFixed(1)} · Maint ₹${dM.toFixed(1)} · CapEx ₹${dC.toFixed(1)}</span></div>
        </div>
        <div class="stack-row">
          <div class="stack-head"><span>Electric Bus (${state.year})</span><b class="mono" style="color:var(--accent)">₹${(eE + eM + eC).toFixed(1)}/km</b></div>
          <div class="stack-bar">
            <div class="stack-seg" style="width:${(100 * eE / maxBar).toFixed(1)}%;background:#2DD4BF" title="Electricity: ₹${eE.toFixed(1)}/km"></div>
            <div class="stack-seg" style="width:${(100 * eM / maxBar).toFixed(1)}%;background:#818CF8" title="Maintenance: ₹${eM.toFixed(1)}/km"></div>
            <div class="stack-seg" style="width:${(100 * eC / maxBar).toFixed(1)}%;background:#64748B" title="CapEx/BaaS: ₹${eC.toFixed(1)}/km"></div>
          </div>
          <div class="ctrl-hint"><span>Energy ₹${eE.toFixed(1)} · Maint ₹${eM.toFixed(1)} · CapEx/BaaS ₹${eC.toFixed(1)}</span></div>
        </div>
      `;

      // Render 12-Year Cumulative Cost Curve (per representative bus @ avg daily km)
      const avgKbd = elecBuses > 0 ? Math.min(420, Math.max(160, elecDailyKm / elecBuses)) : 260;
      renderCashflowChart(avgEvCapex, dF + dM, eE + eM + (state.params.swap ? 4.4 * (1 + state.params.frictionPct / 100) : 0), avgKbd);
    }
  }

  function renderCashflowChart(evCapexLakh, dOpexKm, eOpexKm, avgKbd) {
    const svg = $('cashflowSvg');
    const annKm = avgKbd * OP_DAYS;
    const dPoints = [];
    const ePoints = [];
    for (let y = 0; y <= LIFE_YEARS; y++) {
      dPoints.push(DIESEL_CAPEX_LAKH + (dOpexKm * annKm * y) / 1e5);
      ePoints.push(evCapexLakh + (eOpexKm * annKm * y) / 1e5);
    }

    const maxY = Math.max(dPoints[LIFE_YEARS], ePoints[LIFE_YEARS], 100) * 1.08;
    const padL = 40, padR = 14, padT = 14, padB = 22;
    const cw = 380 - padL - padR;
    const ch = 148 - padT - padB;
    const sx = (y) => padL + (y / LIFE_YEARS) * cw;
    const sy = (v) => padT + ch - (v / maxY) * ch;

    const poly = (pts) => pts.map((v, y) => `${sx(y).toFixed(1)},${sy(v).toFixed(1)}`).join(' ');

    // Exact breakeven year
    const annSaveLakh = ((dOpexKm - eOpexKm) * annKm) / 1e5;
    const beYear = annSaveLakh > 0 ? Math.max(0, (evCapexLakh - DIESEL_CAPEX_LAKH) / annSaveLakh) : null;
    const lifeSaveLakh = dPoints[LIFE_YEARS] - ePoints[LIFE_YEARS];

    $('breakevenTag').textContent = beYear !== null && beYear <= LIFE_YEARS
      ? `Breakeven: Yr ${beYear.toFixed(1)} · Net +₹${Math.round(lifeSaveLakh)}L`
      : (lifeSaveLakh > 0 ? `Net +₹${Math.round(lifeSaveLakh)}L` : 'No 12-yr breakeven');

    const gridLines = [0, 0.5, 1].map((f) => {
      const val = Math.round(maxY * f);
      const yy = sy(val);
      return `<line x1="${padL}" y1="${yy.toFixed(1)}" x2="${380 - padR}" y2="${yy.toFixed(1)}" stroke="var(--line)" stroke-dasharray="2,3"/>
        <text x="${padL - 5}" y="${(yy + 3).toFixed(1)}" text-anchor="end" fill="var(--muted)" font-size="9" font-family="IBM Plex Mono">₹${val}L</text>`;
    }).join('');

    const xTicks = [0, 3, 6, 9, 12].map((y) =>
      `<text x="${sx(y).toFixed(1)}" y="${148 - 6}" text-anchor="middle" fill="var(--muted)" font-size="9" font-family="IBM Plex Mono">Y${y}</text>`
    ).join('');

    let beMarker = '';
    if (beYear !== null && beYear > 0 && beYear <= LIFE_YEARS) {
      const bx = sx(beYear);
      const by = sy(DIESEL_CAPEX_LAKH + (dOpexKm * annKm * beYear) / 1e5);
      beMarker = `
        <line x1="${bx.toFixed(1)}" y1="${by.toFixed(1)}" x2="${bx.toFixed(1)}" y2="${padT + ch}" stroke="var(--good)" stroke-dasharray="2,2"/>
        <circle cx="${bx.toFixed(1)}" cy="${by.toFixed(1)}" r="4" fill="var(--good)" stroke="var(--surface)" stroke-width="1.5"/>
        <text x="${Math.min(320, bx + 6).toFixed(1)}" y="${Math.max(22, by - 6).toFixed(1)}" fill="var(--good)" font-size="9.5" font-weight="600" font-family="IBM Plex Mono">Yr ${beYear.toFixed(1)}</text>
      `;
    }

    svg.innerHTML = `
      ${gridLines}
      ${xTicks}
      <polyline points="${poly(dPoints)}" fill="none" stroke="#F59E0B" stroke-width="2.2"/>
      <polyline points="${poly(ePoints)}" fill="none" stroke="#2DD4BF" stroke-width="2.4"/>
      ${beMarker}
      <text x="${380 - padR}" y="${Math.max(12, sy(dPoints[LIFE_YEARS]) - 4).toFixed(1)}" text-anchor="end" fill="#F59E0B" font-size="9.5" font-weight="600" font-family="IBM Plex Mono">Diesel ₹${Math.round(dPoints[LIFE_YEARS])}L</text>
      <text x="${380 - padR}" y="${Math.min(padT + ch - 2, sy(ePoints[LIFE_YEARS]) + 11).toFixed(1)}" text-anchor="end" fill="#2DD4BF" font-size="9.5" font-weight="600" font-family="IBM Plex Mono">EV ₹${Math.round(ePoints[LIFE_YEARS])}L</text>
    `;
  }

  // Render Route List (Tab 2)
  function renderRouteList() {
    const list = state.filtered;
    const box = $('routeList');
    $('listCount').textContent = `${list.length.toLocaleString()} routes`;
    const slice = list.slice(0, state.pageLimit);

    box.innerHTML = slice.map((i) => {
      const r = state.routes[i];
      const er = state.evRows[i];
      const c = state.computed[i];
      const sel = state.selectedRouteIdx === i ? ' selected' : '';
      const saveCls = c.netSaveKm >= 0 ? 'pos' : 'neg';
      const saveTxt = `${c.netSaveKm >= 0 ? '+' : ''}₹${c.netSaveKm.toFixed(1)}/km`;
      return `<div class="r-row${sel}" data-ridx="${i}">
        <div class="r-top">
          <div class="r-title">${esc(r.f)} → ${esc(r.t)}</div>
          <span class="badge p${er.p}">P${er.p} · ${er._yr}</span>
        </div>
        <div class="r-metrics">
          <span>${esc(r.o)}</span>
          <span>${Math.round(er.dk)} km</span>
          <span>${er.b} bus${er.b > 1 ? 'es' : ''}</span>
          <span class="${saveCls}">${saveTxt}</span>
          <span>PB ${c.paybackYrs.toFixed(1)}y</span>
          ${er.g ? `<span style="color:var(--ghat)">Ghat</span>` : ''}
        </div>
      </div>`;
    }).join('') || '<div class="caveat-box" style="margin:12px">No routes match the current filters.</div>';

    const pager = $('pager');
    if (list.length > state.pageLimit) {
      pager.hidden = false;
      $('btnMore').textContent = `Load more (${(list.length - state.pageLimit).toLocaleString()} left)`;
    } else {
      pager.hidden = true;
    }

    box.querySelectorAll('.r-row').forEach((el) => {
      el.onclick = () => selectRoute(Number(el.dataset.ridx), true);
    });
  }

  function renderDossier(idx) {
    const box = $('routeDossier');
    if (idx === null || idx < 0) { box.hidden = true; return; }
    const r = state.routes[idx];
    const er = state.evRows[idx];
    const c = state.computed[idx];
    const lifeSaveBusLakh = (c.netSaveKm * er.kbd * OP_DAYS * LIFE_YEARS) / 1e5;

    box.hidden = false;
    box.innerHTML = `
      <div class="dossier-head">
        <div>
          <div class="dossier-title">${esc(r.f)} → ${esc(r.t)}</div>
          <div class="muted mono" style="font-size:10.8px">${esc(r.o)} · ${r.n ? r.n + ' trips/day' : 'urban duty'} · ${Math.round(er.dk)} km · ${er.b} est. bus${er.b > 1 ? 'es' : ''} (${Math.round(er.kbd)} km/bus/day)</div>
        </div>
        <button class="pill-btn" id="btnCloseDossier" style="padding:2px 8px;font-size:11px">✕</button>
      </div>
      <div class="dossier-badges">
        <span class="badge p${er.p}">Phase ${er.p} (Target ${er._yr})</span>
        <span class="badge">Score ${er.sc}/100</span>
        <span class="badge">Predictability ${er.pr}/100</span>
        ${er.g ? `<span class="badge ghat">${esc(er.gn)}</span>` : ''}
        <span class="badge">${c.rangeOk ? 'Range OK' : 'Needs Swap/Mid-Charge'}</span>
      </div>
      <table class="cmp-table">
        <thead><tr><th>Unit Cost (₹/km)</th><th>Local Diesel</th><th>Electric (${state.year})</th></tr></thead>
        <tbody>
          <tr><td>Fuel / Energy</td><td>₹${c.dFuel.toFixed(1)}</td><td>₹${c.eEnergy.toFixed(1)}</td></tr>
          <tr><td>Maintenance</td><td>₹${c.dMaint.toFixed(1)}</td><td>₹${c.eMaint.toFixed(1)}</td></tr>
          <tr><td>Amortized CapEx / BaaS</td><td>₹${c.dCapex.toFixed(1)}</td><td>₹${c.eCapexKm.toFixed(1)}</td></tr>
          <tr class="total"><td>Total TCO / km</td><td>₹${c.dTco.toFixed(1)}</td><td style="color:var(--accent)">₹${c.eTco.toFixed(1)}</td></tr>
        </tbody>
      </table>
      <div class="dossier-note">
        <b>Recommended Strategy:</b> ${esc(c.strategy)}.<br>
        <b>Lifecycle Impact:</b> ${c.netSaveKm >= 0 ? 'Saves' : 'Costs'} <b style="color:${c.netSaveKm >= 0 ? 'var(--good)' : 'var(--danger)'}">₹${Math.abs(c.netSaveKm).toFixed(1)}/km</b> (Payback <b>${c.paybackYrs.toFixed(1)} yrs</b>, 12-yr net <b>${lifeSaveBusLakh >= 0 ? '+' : ''}₹${lifeSaveBusLakh.toFixed(0)}L/bus</b>).
      </div>
    `;
    $('btnCloseDossier').onclick = clearSelection;
  }

  // Render Top 18 Swap & Solar Hubs (Tab 3)
  function renderHubList() {
    const box = $('hubList');
    box.innerHTML = state.swapHubs.map((h, k) => {
      const active = state.selectedHubIdx === h.idx ? ' active' : '';
      const swapBays = Math.max(2, Math.min(14, Math.ceil(h.long_corridor_km_day / 9500)));
      const solarMw = (h.long_corridor_km_day * 0.000042).toFixed(1);
      return `<div class="hub-row${active}" data-hub="${h.idx}">
        <div>
          <b>#${k + 1} ${esc(h.name)}</b>
          <span class="sub">${h.out_routes} routes · ${h.daily_deps} deps/d · ~${swapBays} swap bays · ~${solarMw} MW solar</span>
        </div>
        <div class="hub-val">${(h.long_corridor_km_day / 1000).toFixed(1)}k km/d</div>
      </div>`;
    }).join('');

    box.querySelectorAll('.hub-row').forEach((el) => {
      el.onclick = () => selectHub(Number(el.dataset.hub), true);
    });
  }

  function selectRoute(idx, zoomTo) {
    state.selectedRouteIdx = idx;
    state.selectedHubIdx = null;
    switchTab('queue');
    renderDossier(idx);
    renderRouteList();
    renderHubList();
    updateSelectionBanner();
    if (zoomTo) {
      const r = state.routes[idx];
      if (r && r.sh != null) {
        const flat = state.shapes[r.sh];
        let minLat = 90, maxLat = -90, minLon = 180, maxLon = -180;
        for (let k = 0; k < flat.length; k += 2) {
          if (flat[k] < minLat) minLat = flat[k];
          if (flat[k] > maxLat) maxLat = flat[k];
          if (flat[k + 1] < minLon) minLon = flat[k + 1];
          if (flat[k + 1] > maxLon) maxLon = flat[k + 1];
        }
        fitBox({ minLat: minLat - 0.18, maxLat: maxLat + 0.18, minLon: minLon - 0.22, maxLon: maxLon + 0.22 });
      }
    }
    renderMap();
  }

  function selectHub(stopIdx, zoomTo) {
    state.selectedHubIdx = state.selectedHubIdx === stopIdx ? null : stopIdx;
    state.selectedRouteIdx = null;
    $('routeDossier').hidden = true;
    applyFilters();
    updateDashboardMetrics();
    renderHubList();
    if (zoomTo && state.selectedHubIdx !== null) {
      const st = state.stops[stopIdx];
      fitBox({ minLat: st[2] - 1.0, maxLat: st[2] + 1.0, minLon: st[3] - 1.2, maxLon: st[3] + 1.2 });
    }
    renderMap();
  }

  function clearSelection() {
    state.selectedRouteIdx = null;
    state.selectedHubIdx = null;
    $('routeDossier').hidden = true;
    applyFilters();
    updateDashboardMetrics();
    renderHubList();
    renderMap();
  }

  function updateSelectionBanner() {
    const b = $('selBanner');
    const clr = $('btnClearSel');
    if (state.selectedRouteIdx !== null) {
      const r = state.routes[state.selectedRouteIdx];
      const er = state.evRows[state.selectedRouteIdx];
      const c = state.computed[state.selectedRouteIdx];
      b.hidden = false;
      clr.hidden = false;
      b.innerHTML = `<span><b>${esc(r.f)} → ${esc(r.t)}</b> · Phase ${er.p} (${er._yr}) · EV ₹${c.eTco.toFixed(1)} vs Diesel ₹${c.dTco.toFixed(1)}/km</span><button id="bnClr">Clear</button>`;
      $('bnClr').onclick = clearSelection;
    } else if (state.selectedHubIdx !== null) {
      const st = state.stops[state.selectedHubIdx];
      b.hidden = false;
      clr.hidden = false;
      b.innerHTML = `<span>Swap &amp; Solar Hub: <b>${esc(st[1])}</b> · ${state.filtered.length} radiating corridors</span><button id="bnClr">Clear</button>`;
      $('bnClr').onclick = clearSelection;
    } else {
      b.hidden = true;
      clr.hidden = true;
    }
  }

  // Canvas Map Renderer
  function cssVar(name) {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  }

  function renderMap() {
    if (!state.web) return;
    const dark = state.theme === 'dark';
    const cLand = cssVar('--land');
    const cLandStroke = cssVar('--land-stroke');
    const cSea = cssVar('--sea');
    const cGrid = cssVar('--grid');
    const cInk = cssVar('--ink');
    const cAccent = cssVar('--accent');
    const cDiesel = cssVar('--diesel');
    const cSwap = cssVar('--swap');
    const cGhat = cssVar('--ghat');
    const phaseCols = ['', cssVar('--p1'), cssVar('--p2'), cssVar('--p3'), cssVar('--p4')];

    ctx.fillStyle = cSea;
    ctx.fillRect(0, 0, W, H);

    // Subtle Graticule
    ctx.strokeStyle = cGrid;
    ctx.lineWidth = 1;
    ctx.beginPath();
    for (let lon = 72; lon <= 82; lon += 2) {
      const [x1, y1] = project(14, lon);
      const [x2, y2] = project(24, lon);
      ctx.moveTo(x1, y1); ctx.lineTo(x2, y2);
    }
    for (let lat = 15; lat <= 23; lat += 2) {
      const [x1, y1] = project(lat, 71);
      const [x2, y2] = project(lat, 82);
      ctx.moveTo(x1, y1); ctx.lineTo(x2, y2);
    }
    ctx.stroke();

    // Maharashtra Outline
    if (state.outline.length) {
      ctx.beginPath();
      for (let i = 0; i < state.outline.length; i++) {
        const [x, y] = project(state.outline[i][0], state.outline[i][1]);
        if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
      }
      ctx.closePath();
      ctx.fillStyle = cLand;
      ctx.fill();
      ctx.strokeStyle = cLandStroke;
      ctx.lineWidth = 1.25;
      ctx.stroke();
    }

    const hasSel = state.selectedRouteIdx !== null;
    const list = state.filtered;

    // Pass 1: Still-Diesel routes in selected year (subtle background)
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';
    for (let k = 0; k < list.length; k++) {
      const i = list[k];
      if (hasSel && i === state.selectedRouteIdx) continue;
      const r = state.routes[i];
      const c = state.computed[i];
      if (r.sh == null || c.electrifiedNow) continue;
      const flat = state.shapes[r.sh];
      if (!flat || flat.length < 4) continue;
      ctx.strokeStyle = cDiesel;
      ctx.globalAlpha = hasSel ? 0.04 : 0.14;
      ctx.lineWidth = 0.85;
      ctx.beginPath();
      for (let m = 0; m < flat.length; m += 2) {
        const [x, y] = project(flat[m], flat[m + 1]);
        if (m === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
      }
      ctx.stroke();
    }

    // Pass 2: Electrified corridors by Year (glowing in phase color)
    for (let k = 0; k < list.length; k++) {
      const i = list[k];
      if (hasSel && i === state.selectedRouteIdx) continue;
      const r = state.routes[i];
      const er = state.evRows[i];
      const c = state.computed[i];
      if (r.sh == null || !c.electrifiedNow) continue;
      const flat = state.shapes[r.sh];
      if (!flat || flat.length < 4) continue;

      const alpha = hasSel ? 0.09 : Math.min(0.76, 0.18 + Math.log1p(er.b) * 0.18);
      const lw = hasSel ? 0.9 : Math.min(3.1, 0.8 + Math.log1p(er.b) * 0.52);

      ctx.strokeStyle = state.ghatOnly ? cGhat : phaseCols[er.p];
      ctx.globalAlpha = alpha;
      ctx.lineWidth = lw;
      ctx.beginPath();
      for (let m = 0; m < flat.length; m += 2) {
        const [x, y] = project(flat[m], flat[m + 1]);
        if (m === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
      }
      ctx.stroke();
    }
    ctx.globalAlpha = 1;

    // Highlighted selected corridor
    if (hasSel) {
      const r = state.routes[state.selectedRouteIdx];
      const er = state.evRows[state.selectedRouteIdx];
      if (r && r.sh != null) {
        const flat = state.shapes[r.sh];
        ctx.save();
        ctx.strokeStyle = phaseCols[er.p] || cAccent;
        ctx.globalAlpha = 0.28;
        ctx.lineWidth = 9;
        ctx.beginPath();
        for (let m = 0; m < flat.length; m += 2) {
          const [x, y] = project(flat[m], flat[m + 1]);
          if (m === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
        }
        ctx.stroke();
        ctx.globalAlpha = 1;
        ctx.lineWidth = 3.2;
        ctx.stroke();
        ctx.restore();
      }
    }

    // Major city reference dots & labels (minimalist)
    const majorLabels = [];
    ctx.font = '600 10.5px "Plus Jakarta Sans", sans-serif';
    for (let i = 0; i < state.stops.length; i++) {
      const st = state.stops[i];
      if (st[6] < 220) continue;
      const [x, y] = project(st[2], st[3]);
      if (x < 0 || x > W || y < 0 || y > H) continue;
      let clash = false;
      for (let j = 0; j < majorLabels.length; j++) {
        if (Math.abs(majorLabels[j][0] - x) < 64 && Math.abs(majorLabels[j][1] - y) < 15) {
          clash = true; break;
        }
      }
      if (clash) continue;
      majorLabels.push([x, y]);
      ctx.globalAlpha = 0.72;
      ctx.lineWidth = 3;
      ctx.strokeStyle = dark ? 'rgba(8, 13, 19, 0.85)' : 'rgba(242, 239, 232, 0.9)';
      ctx.strokeText(st[1], x + 7, y + 3.5);
      ctx.fillStyle = cInk;
      ctx.fillText(st[1], x + 7, y + 3.5);
    }
    ctx.globalAlpha = 1;

    // Top 18 Battery-Swap & Daytime-Solar Hub Diamonds
    if (state.showSwapHubs) {
      for (let k = 0; k < state.swapHubs.length; k++) {
        const h = state.swapHubs[k];
        const [x, y] = project(h.lat, h.lon);
        if (x < -14 || x > W + 14 || y < -14 || y > H + 14) continue;
        const isSel = state.selectedHubIdx === h.idx;
        const sz = isSel ? 8.5 : (k < 5 ? 6.5 : 5.0);

        ctx.save();
        ctx.translate(x, y);
        ctx.rotate(Math.PI / 4);
        ctx.fillStyle = cSwap;
        ctx.globalAlpha = isSel ? 0.35 : 0.22;
        ctx.fillRect(-(sz + 3), -(sz + 3), (sz + 3) * 2, (sz + 3) * 2);
        ctx.globalAlpha = 1;
        ctx.fillRect(-sz, -sz, sz * 2, sz * 2);
        ctx.strokeStyle = dark ? '#080D13' : '#FFFFFF';
        ctx.lineWidth = 1.4;
        ctx.strokeRect(-sz, -sz, sz * 2, sz * 2);
        ctx.restore();

        if (isSel || k < 6) {
          ctx.font = '700 10.5px "IBM Plex Mono", monospace';
          ctx.lineWidth = 3;
          ctx.strokeStyle = dark ? 'rgba(8, 13, 19, 0.9)' : 'rgba(242, 239, 232, 0.92)';
          ctx.strokeText(h.name, x + sz + 5, y + 3.5);
          ctx.fillStyle = cSwap;
          ctx.fillText(h.name, x + sz + 5, y + 3.5);
        }
      }
    }
  }

  function hitTest(mx, my) {
    if (state.showSwapHubs) {
      for (let k = 0; k < state.swapHubs.length; k++) {
        const h = state.swapHubs[k];
        const [x, y] = project(h.lat, h.lon);
        if (Math.hypot(mx - x, my - y) < 12) return { kind: 'hub', hub: h };
      }
    }
    let bestRoute = -1, bestDist = 7;
    const list = state.filtered;
    for (let k = 0; k < list.length; k++) {
      const i = list[k];
      const r = state.routes[i];
      if (r.sh == null) continue;
      const flat = state.shapes[r.sh];
      for (let m = 0; m < flat.length - 2; m += 2) {
        const [x1, y1] = project(flat[m], flat[m + 1]);
        const [x2, y2] = project(flat[m + 2], flat[m + 3]);
        const dx = x2 - x1, dy = y2 - y1;
        const l2 = dx * dx + dy * dy;
        let t = l2 > 0 ? ((mx - x1) * dx + (my - y1) * dy) / l2 : 0;
        t = Math.max(0, Math.min(1, t));
        const d = Math.hypot(mx - (x1 + t * dx), my - (y1 + t * dy));
        if (d < bestDist) { bestDist = d; bestRoute = i; }
      }
    }
    if (bestRoute !== -1) return { kind: 'route', idx: bestRoute };
    return null;
  }

  // Tabs & UI Sync Helpers
  function switchTab(tab) {
    $('panelTabs').querySelectorAll('button').forEach((b) => b.classList.toggle('active', b.dataset.tab === tab));
    ['econ', 'queue', 'hubs'].forEach((t) => {
      $('pane-' + t).hidden = t !== tab;
    });
  }

  function syncPhaseChips() {
    $('phaseChips').querySelectorAll('.chip').forEach((b) => {
      b.classList.toggle('active', Number(b.dataset.phase) === state.phaseFilter);
    });
  }

  function syncControlsToState() {
    const p = state.params;
    $('yearSlider').value = state.year;
    $('yearVal').textContent = String(state.year);
    $('yearQuick').querySelectorAll('button').forEach((b) => {
      b.classList.toggle('active', Number(b.dataset.yr) === state.year);
    });
    $('slEvCapex').value = p.evCapexLakh;
    $('valEvCapex').textContent = `₹${p.evCapexLakh} Lakh`;
    $('slRange').value = p.rangeKm;
    $('valRange').textContent = `${p.rangeKm} km`;
    $('slDiesel').value = p.dieselPrice;
    $('valDiesel').textContent = `₹${p.dieselPrice} / L`;
    $('slTariff').value = p.tariff;
    $('valTariff').textContent = `₹${p.tariff.toFixed(1)} / kWh`;
    $('slFriction').value = p.frictionPct;
    $('valFriction').textContent = `${p.frictionPct}%`;

    $('tgSolar').checked = p.solar;
    $('tgSwap').checked = p.swap;
    $('tgChai').checked = p.chai;
    $('tgSecondLife').checked = p.secondLife;
    $('tgGhat').checked = p.ghatRegen;
    $('tgGcc').checked = p.gccSupport;
  }

  function applyPreset(key) {
    $('scenarioPresets').querySelectorAll('.preset-btn').forEach((b) => {
      b.classList.toggle('active', b.dataset.preset === key);
    });
    const p = state.params;
    if (key === 'base2030') {
      state.year = 2030;
      Object.assign(p, { evCapexLakh: 96, rangeKm: 300, dieselPrice: 92, tariff: 5.4, frictionPct: 5, solar: true, swap: false, chai: true, secondLife: true, ghatRegen: true, gccSupport: false });
    } else if (key === 'today2026') {
      state.year = 2026;
      Object.assign(p, { evCapexLakh: 135, rangeKm: 280, dieselPrice: 92, tariff: 7.8, frictionPct: 10, solar: false, swap: false, chai: false, secondLife: false, ghatRegen: true, gccSupport: true });
    } else if (key === 'rural2035') {
      state.year = 2039;
      Object.assign(p, { evCapexLakh: 78, rangeKm: 300, dieselPrice: 96, tariff: 4.5, frictionPct: 5, solar: true, swap: true, chai: true, secondLife: true, ghatRegen: true, gccSupport: true });
    } else if (key === 'friction') {
      state.year = 2034;
      Object.assign(p, { evCapexLakh: 108, rangeKm: 300, dieselPrice: 92, tariff: 7.2, frictionPct: 20, solar: false, swap: false, chai: false, secondLife: false, ghatRegen: true, gccSupport: false });
    }
    syncControlsToState();
    recomputeAll();
  }

  function bindEvents() {
    // Year scrubber & animation
    $('yearSlider').oninput = (e) => {
      state.year = Number(e.target.value);
      state.params.evCapexLakh = defaultCapexForYear(state.year);
      syncControlsToState();
      recomputeAll();
    };
    $('yearQuick').querySelectorAll('button').forEach((b) => {
      b.onclick = () => {
        state.year = Number(b.dataset.yr);
        state.params.evCapexLakh = defaultCapexForYear(state.year);
        syncControlsToState();
        recomputeAll();
      };
    });

    let playTimer = null;
    function togglePlayYear() {
      state.playingYear = !state.playingYear;
      $('btnPlayYear').textContent = state.playingYear ? 'Pause' : 'Play';
      if (state.playingYear) {
        if (state.year >= 2045) state.year = 2026;
        playTimer = setInterval(() => {
          if (!state.playingYear) return;
          state.year = state.year >= 2045 ? 2026 : state.year + 1;
          state.params.evCapexLakh = defaultCapexForYear(state.year);
          syncControlsToState();
          recomputeAll();
        }, 700);
      } else if (playTimer) {
        clearInterval(playTimer);
        playTimer = null;
      }
    }
    $('btnPlayYear').onclick = togglePlayYear;

    // Theme & Guide
    $('btnTheme').onclick = () => {
      state.theme = state.theme === 'dark' ? 'light' : 'dark';
      document.documentElement.dataset.theme = state.theme;
      renderMap();
    };
    $('btnGuide').onclick = () => { $('guideModal').hidden = false; };
    $('btnGuideClose').onclick = () => { $('guideModal').hidden = true; };
    $('guideModal').onclick = (e) => { if (e.target === $('guideModal')) $('guideModal').hidden = true; };

    // Region & Phase & Overlay chips
    $('regionChips').querySelectorAll('.chip').forEach((b) => {
      b.onclick = () => {
        $('regionChips').querySelectorAll('.chip').forEach((x) => x.classList.remove('active'));
        b.classList.add('active');
        fitBox(REGIONS[b.dataset.region]);
        renderMap();
      };
    });
    $('phaseChips').querySelectorAll('.chip').forEach((b) => {
      b.onclick = () => {
        state.phaseFilter = Number(b.dataset.phase);
        syncPhaseChips();
        applyFilters();
        updateDashboardMetrics();
        renderMap();
      };
    });
    $('btnMsrtcOnly').onclick = (e) => {
      state.msrtcOnly = !state.msrtcOnly;
      e.currentTarget.classList.toggle('active', state.msrtcOnly);
      applyFilters();
      updateDashboardMetrics();
      renderMap();
    };
    $('btnGhatOnly').onclick = (e) => {
      state.ghatOnly = !state.ghatOnly;
      e.currentTarget.classList.toggle('active', state.ghatOnly);
      applyFilters();
      updateDashboardMetrics();
      renderMap();
    };
    $('btnSwapHubs').onclick = (e) => {
      state.showSwapHubs = !state.showSwapHubs;
      e.currentTarget.classList.toggle('active', state.showSwapHubs);
      renderMap();
    };

    // Zoom
    $('btnZoomIn').onclick = () => { state.cam.zoom = Math.min(24, state.cam.zoom * 1.35); renderMap(); };
    $('btnZoomOut').onclick = () => { state.cam.zoom = Math.max(0.7, state.cam.zoom / 1.35); renderMap(); };
    $('btnZoomFit').onclick = () => { fitBox(REGIONS.all); renderMap(); };
    $('btnClearSel').onclick = clearSelection;

    // Tabs
    $('panelTabs').querySelectorAll('button').forEach((b) => {
      b.onclick = () => switchTab(b.dataset.tab);
    });

    // Presets
    $('scenarioPresets').querySelectorAll('.preset-btn').forEach((b) => {
      b.onclick = () => applyPreset(b.dataset.preset);
    });

    // Sliders
    $('slEvCapex').oninput = (e) => { state.params.evCapexLakh = Number(e.target.value); syncControlsToState(); recomputeAll(); };
    $('slRange').oninput = (e) => { state.params.rangeKm = Number(e.target.value); syncControlsToState(); recomputeAll(); };
    $('slDiesel').oninput = (e) => { state.params.dieselPrice = Number(e.target.value); syncControlsToState(); recomputeAll(); };
    $('slTariff').oninput = (e) => { state.params.tariff = Number(e.target.value); syncControlsToState(); recomputeAll(); };
    $('slFriction').oninput = (e) => { state.params.frictionPct = Number(e.target.value); syncControlsToState(); recomputeAll(); };

    $('tariffPresets').querySelectorAll('button').forEach((b) => {
      b.onclick = () => {
        $('tariffPresets').querySelectorAll('button').forEach((x) => x.classList.remove('active'));
        b.classList.add('active');
        state.params.tariff = Number(b.dataset.t);
        syncControlsToState();
        recomputeAll();
      };
    });

    // Tradeoff switches
    $('tgSolar').onchange = (e) => { state.params.solar = e.target.checked; recomputeAll(); };
    $('tgSwap').onchange = (e) => { state.params.swap = e.target.checked; recomputeAll(); };
    $('tgChai').onchange = (e) => { state.params.chai = e.target.checked; recomputeAll(); };
    $('tgSecondLife').onchange = (e) => { state.params.secondLife = e.target.checked; recomputeAll(); };
    $('tgGhat').onchange = (e) => { state.params.ghatRegen = e.target.checked; recomputeAll(); };
    $('tgGcc').onchange = (e) => { state.params.gccSupport = e.target.checked; recomputeAll(); };

    // Queue filters
    $('searchInput').oninput = (e) => { state.query = e.target.value; applyFilters(); renderMap(); };
    $('chkViableOnly').onchange = (e) => { state.viableOnly = e.target.checked; applyFilters(); renderMap(); };
    $('sortSelect').onchange = (e) => { state.sortBy = e.target.value; applyFilters(); };
    $('btnMore').onclick = () => { state.pageLimit += 80; renderRouteList(); };

    // Canvas Pan / Zoom / Hover / Click
    let dragMoved = false;
    canvas.addEventListener('mousedown', (e) => {
      dragMoved = false;
      state.drag = { x: e.clientX, y: e.clientY, cx: state.cam.cx, cy: state.cam.cy };
      canvas.classList.add('dragging');
    });
    window.addEventListener('mousemove', (e) => {
      if (state.drag) {
        const dx = e.clientX - state.drag.x;
        const dy = e.clientY - state.drag.y;
        if (Math.hypot(dx, dy) > 4) dragMoved = true;
        const s = baseScale() * state.cam.zoom;
        state.cam.cx = state.drag.cx - dx / (COS_LAT * s);
        state.cam.cy = state.drag.cy + dy / s;
        renderMap();
        return;
      }
      const rect = canvas.getBoundingClientRect();
      const mx = e.clientX - rect.left;
      const my = e.clientY - rect.top;
      if (mx < 0 || my < 0 || mx > W || my > H) { $('mapTip').hidden = true; return; }
      const hit = hitTest(mx, my);
      const tip = $('mapTip');
      if (!hit) { tip.hidden = true; canvas.style.cursor = 'grab'; return; }
      canvas.style.cursor = 'pointer';
      tip.hidden = false;
      tip.style.left = Math.min(W - 260, mx + 14) + 'px';
      tip.style.top = Math.min(H - 80, my + 12) + 'px';
      if (hit.kind === 'hub') {
        const h = hit.hub;
        tip.innerHTML = `<b>${esc(h.name)} · Swap &amp; Solar Hub</b>
          <div class="t-sub">${(h.long_corridor_km_day / 1000).toFixed(1)}k long-corridor km/d · ${h.out_routes} routes</div>`;
      } else {
        const r = state.routes[hit.idx];
        const er = state.evRows[hit.idx];
        const c = state.computed[hit.idx];
        tip.innerHTML = `<b>${esc(r.f)} → ${esc(r.t)}</b>
          <div class="t-sub">P${er.p} (${er._yr}) · ${Math.round(er.dk)} km · EV ₹${c.eTco.toFixed(1)} vs Diesel ₹${c.dTco.toFixed(1)}/km${er.g ? ' · ' + esc(er.gn) : ''}</div>`;
      }
    });
    window.addEventListener('mouseup', () => {
      state.drag = null;
      canvas.classList.remove('dragging');
    });
    canvas.addEventListener('click', (e) => {
      if (dragMoved) return;
      const rect = canvas.getBoundingClientRect();
      const hit = hitTest(e.clientX - rect.left, e.clientY - rect.top);
      if (!hit) return;
      if (hit.kind === 'hub') selectHub(hit.hub.idx, false);
      else selectRoute(hit.idx, false);
    });
    canvas.addEventListener('wheel', (e) => {
      e.preventDefault();
      const factor = e.deltaY < 0 ? 1.18 : 1 / 1.18;
      state.cam.zoom = Math.max(0.7, Math.min(24, state.cam.zoom * factor));
      renderMap();
    }, { passive: false });

    // Keyboard shortcuts
    window.addEventListener('keydown', (e) => {
      if (e.target.tagName === 'INPUT' || e.target.tagName === 'SELECT') return;
      if (e.code === 'Space') { e.preventDefault(); togglePlayYear(); }
      else if (e.key === 'Escape') {
        if (!$('guideModal').hidden) $('guideModal').hidden = true;
        else clearSelection();
      } else if (e.key === '?') {
        $('guideModal').hidden = !$('guideModal').hidden;
      }
    });

    window.addEventListener('resize', () => { resizeCanvas(); renderMap(); });
  }

  async function init() {
    resizeCanvas();
    bindEvents();
    const [webRes, evRes] = await Promise.all([
      fetch('./data/mahabus_web.json'),
      fetch('./data/mahabus_ev.json'),
    ]);
    state.web = await webRes.json();
    state.ev = await evRes.json();

    state.routes = state.web.routes;
    state.stops = state.web.stops;
    state.shapes = state.web.shapes;
    state.outline = state.web.outline || [];
    state.evRows = state.ev.rows;
    state.swapHubs = state.ev.summary.top_swap_hubs || [];

    for (let i = 0; i < state.routes.length; i++) {
      const r = state.routes[i];
      const er = state.evRows[i];
      r._idx = i;
      r._hay = `${r.f} ${r.t} ${r.o} ${r.r || ''} ${er.gn || ''} ${(r.v || []).join(' ')}`.toLowerCase();
    }

    assignRolloutYears();
    fitBox(REGIONS.all);
    syncControlsToState();
    renderHubList();
    recomputeAll();
  }

  init().catch((err) => {
    console.error('MahaBus EV init failed:', err);
  });
})();

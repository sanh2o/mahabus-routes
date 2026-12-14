/* Hydrates MahaBus Research Monograph tables & publication SVG figures from mahabus_ev.json */
(function () {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s || '').replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  }[c]));

  function renderCashflowFigure() {
    const svg = $('paperCashflowSvg');
    if (!svg) return;
    // 12-year cumulative cost per 12m bus @ 280 km/day, 320 days/yr = 89,600 km/yr
    const annKm = 280 * 320;
    const years = 12;
    const series = [
      { name: 'Local Diesel (₹48L)', color: '#C0553A', capex: 48, opexKm: 23.0 + 9.6 },
      { name: 'EV 2026 Grid (₹135L)', color: '#B58129', capex: 135, opexKm: 8.7 + 4.8 },
      { name: 'EV 2030 Solar Blend (₹96L)', color: '#1A6B6D', capex: 96, opexKm: 6.0 + 4.6 },
    ];

    const pts = series.map((s) => {
      const arr = [];
      for (let y = 0; y <= years; y++) {
        arr.push(s.capex + (s.opexKm * annKm * y) / 1e5);
      }
      return arr;
    });

    const maxY = Math.max(...pts.map((a) => a[years])) * 1.08;
    const padL = 56, padR = 165, padT = 18, padB = 30;
    const cw = 720 - padL - padR;
    const ch = 235 - padT - padB;
    const sx = (y) => padL + (y / years) * cw;
    const sy = (v) => padT + ch - (v / maxY) * ch;

    const grid = [0, 100, 200, 300, 400].filter((v) => v <= maxY).map((v) => {
      const yy = sy(v);
      return `<line x1="${padL}" y1="${yy.toFixed(1)}" x2="${padL + cw}" y2="${yy.toFixed(1)}" stroke="#D6D1C6" stroke-dasharray="3,3"/>
        <text x="${padL - 8}" y="${(yy + 4).toFixed(1)}" text-anchor="end" fill="#67727B" font-size="11" font-family="IBM Plex Mono">₹${v}L</text>`;
    }).join('');

    const xAxis = [0, 2, 4, 6, 8, 10, 12].map((y) =>
      `<text x="${sx(y).toFixed(1)}" y="${235 - 9}" text-anchor="middle" fill="#67727B" font-size="11" font-family="IBM Plex Mono">Yr ${y}</text>`
    ).join('');

    const lines = series.map((s, idx) => {
      const poly = pts[idx].map((v, y) => `${sx(y).toFixed(1)},${sy(v).toFixed(1)}`).join(' ');
      const endY = sy(pts[idx][years]);
      const endVal = Math.round(pts[idx][years]);
      return `<polyline points="${poly}" fill="none" stroke="${s.color}" stroke-width="${idx === 2 ? 3 : 2.3}"/>
        <circle cx="${sx(years).toFixed(1)}" cy="${endY.toFixed(1)}" r="4" fill="${s.color}"/>
        <text x="${(padL + cw + 10).toFixed(1)}" y="${(endY + 4).toFixed(1)}" fill="${s.color}" font-size="11.5" font-weight="600" font-family="IBM Plex Mono">${esc(s.name.split(' (')[0])} · ₹${endVal}L</text>`;
    }).join('');

    // Breakeven annotation for 2030 EV vs Diesel
    const be2030 = (96 - 48) / (((32.6 - 10.6) * annKm) / 1e5); // ~2.44 yrs
    const bx = sx(be2030);
    const by = sy(48 + (32.6 * annKm * be2030) / 1e5);

    svg.innerHTML = `
      ${grid}
      ${xAxis}
      <line x1="${padL}" y1="${padT + ch}" x2="${padL + cw}" y2="${padT + ch}" stroke="#B6B0A2"/>
      ${lines}
      <line x1="${bx.toFixed(1)}" y1="${by.toFixed(1)}" x2="${bx.toFixed(1)}" y2="${padT + ch}" stroke="#1A6B6D" stroke-dasharray="3,3"/>
      <circle cx="${bx.toFixed(1)}" cy="${by.toFixed(1)}" r="5" fill="#1A6B6D" stroke="#FAF8F3" stroke-width="2"/>
      <text x="${(bx + 7).toFixed(1)}" y="${(by - 8).toFixed(1)}" fill="#1A6B6D" font-size="11" font-weight="600" font-family="IBM Plex Mono">2030 Breakeven: Yr ${be2030.toFixed(1)}</text>
    `;
  }

  function renderPhaseChart(phases) {
    const svg = $('phaseChartSvg');
    if (!svg || !phases || !phases.length) return;
    const colors = ['#1A6B6D', '#B58129', '#445B7E', '#C0553A'];
    const padL = 56, padR = 24, padT = 22, padB = 34;
    const cw = 720 - padL - padR;
    const ch = 190 - padT - padB;
    const maxBuses = Math.max(...phases.map((p) => p.buses)) * 1.15;
    const colW = cw / phases.length;

    const grid = [0, 1000, 2000, 3000, 4000].filter((v) => v <= maxBuses).map((v) => {
      const yy = padT + ch - (v / maxBuses) * ch;
      return `<line x1="${padL}" y1="${yy.toFixed(1)}" x2="${padL + cw}" y2="${yy.toFixed(1)}" stroke="#D6D1C6" stroke-dasharray="3,3"/>
        <text x="${padL - 8}" y="${(yy + 4).toFixed(1)}" text-anchor="end" fill="#67727B" font-size="10.5" font-family="IBM Plex Mono">${v.toLocaleString()}</text>`;
    }).join('');

    const bars = phases.map((p, idx) => {
      const cx = padL + idx * colW + colW * 0.5;
      const bw = Math.min(86, colW * 0.56);
      const bh = (p.buses / maxBuses) * ch;
      const y = padT + ch - bh;
      return `
        <rect x="${(cx - bw / 2).toFixed(1)}" y="${y.toFixed(1)}" width="${bw.toFixed(1)}" height="${bh.toFixed(1)}" rx="5" fill="${colors[idx]}" opacity="0.92"/>
        <text x="${cx.toFixed(1)}" y="${(y - 6).toFixed(1)}" text-anchor="middle" fill="#1F272D" font-size="11.5" font-weight="600" font-family="IBM Plex Mono">${p.buses.toLocaleString()} buses (${p.bus_share_pct}%)</text>
        <text x="${cx.toFixed(1)}" y="${(padT + ch + 15).toFixed(1)}" text-anchor="middle" fill="#1F272D" font-size="11" font-weight="600" font-family="Plus Jakarta Sans">${esc(p.label)}</text>
        <text x="${cx.toFixed(1)}" y="${(padT + ch + 28).toFixed(1)}" text-anchor="middle" fill="#67727B" font-size="10" font-family="IBM Plex Mono">${p.annual_diesel_million_l}M L/yr diesel</text>
      `;
    }).join('');

    svg.innerHTML = `${grid}<line x1="${padL}" y1="${padT + ch}" x2="${padL + cw}" y2="${padT + ch}" stroke="#B6B0A2"/>${bars}`;
  }

  async function init() {
    renderCashflowFigure();
    const res = await fetch('./data/mahabus_ev.json');
    const ev = await res.json();
    const s = ev.summary;

    // Hydrate KPI cards
    $('stUnder300').textContent = `${s.routes_under_300km_pct}%`;
    $('stUnder300Sub').textContent = `${s.routes_under_300km.toLocaleString()} / ${s.total_routes.toLocaleString()} routes (${(100 * s.msrtc_routes_under_300km / s.msrtc_total).toFixed(1)}% MSRTC)`;
    $('stFleet').textContent = s.total_est_buses.toLocaleString();
    $('stFleetSub').textContent = `${(s.total_daily_km / 1e6).toFixed(2)}M km/day across Maharashtra`;
    $('stGhat').textContent = s.ghat_routes.toLocaleString();
    $('stGhatSub').textContent = `${s.ghat_buses.toLocaleString()} buses on Sahyadri hill passes`;
    if (s.phases && s.phases[0]) {
      $('stP1').textContent = `${s.phases[0].bus_share_pct}%`;
      $('stP1Sub').textContent = `${s.phases[0].buses.toLocaleString()} buses · ${s.phases[0].annual_diesel_million_l}M L/yr diesel`;
    }

    // Hydrate Phase Table
    let totR = 0, totB = 0, totKm = 0, totD = 0;
    const rowsHtml = s.phases.map((p) => {
      totR += p.routes; totB += p.buses; totKm += p.daily_km; totD += p.annual_diesel_million_l;
      return `<tr>
        <td><span class="pill-tag p${p.phase}">${esc(p.label)}</span></td>
        <td>${esc(p.title)}</td>
        <td class="num">${p.routes.toLocaleString()}</td>
        <td class="num">${p.buses.toLocaleString()}</td>
        <td class="num">${p.bus_share_pct}%</td>
        <td class="num">${p.daily_km.toLocaleString()}</td>
        <td class="num">${p.annual_diesel_million_l.toFixed(1)}M L/yr</td>
      </tr>`;
    }).join('');
    $('phaseTableBody').innerHTML = rowsHtml + `<tr style="background:var(--surface2);font-weight:700">
      <td colspan="2">Total Mapped Maharashtra Fleet (2026–2045)</td>
      <td class="num">${totR.toLocaleString()}</td>
      <td class="num">${totB.toLocaleString()}</td>
      <td class="num">100.0%</td>
      <td class="num">${totKm.toLocaleString()}</td>
      <td class="num">${totD.toFixed(1)}M L/yr</td>
    </tr>`;

    renderPhaseChart(s.phases);

    // Hydrate Top 12 Swap/Solar Hubs
    const hubs = (s.top_swap_hubs || []).slice(0, 12);
    $('hubTableBody').innerHTML = hubs.map((h, k) => {
      const bays = Math.max(2, Math.min(14, Math.ceil(h.long_corridor_km_day / 9500)));
      const mw = (h.long_corridor_km_day * 0.000042).toFixed(1);
      return `<tr>
        <td><b>#${k + 1} ${esc(h.name)}</b></td>
        <td class="num">${h.out_routes.toLocaleString()}</td>
        <td class="num">${h.daily_deps.toLocaleString()}</td>
        <td class="num">${h.long_corridor_km_day.toLocaleString()} km</td>
        <td class="num">${bays} bays</td>
        <td class="num">${mw} MW PV</td>
      </tr>`;
    }).join('');
  }

  init().catch((err) => console.error('MahaBus paper hydration failed:', err));
})();

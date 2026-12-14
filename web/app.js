/* MahaBus Interactive Map & Metrics Atlas
 * Zero-dependency Canvas cartography, live road-snapped bus interpolation,
 * hub spider-web filtering, full departure timetables & network analytics.
 */
(function () {
  'use strict';

  const $ = (id) => document.getElementById(id);

  const REGIONS = {
    all: { minLat: 15.4, maxLat: 22.3, minLon: 72.3, maxLon: 80.9 },
    mmr_pune: { minLat: 18.2, maxLat: 19.6, minLon: 72.65, maxLon: 74.35 },
    western: { minLat: 16.3, maxLat: 19.3, minLon: 73.1, maxLon: 76.2 },
    konkan: { minLat: 15.5, maxLat: 19.6, minLon: 72.6, maxLon: 74.1 },
    marathwada: { minLat: 17.5, maxLat: 20.6, minLon: 74.5, maxLon: 78.2 },
    vidarbha: { minLat: 18.7, maxLat: 21.8, minLon: 76.2, maxLon: 80.8 },
  };

  const state = {
    data: null,
    routes: [],
    stops: [],
    shapes: [],
    outline: [],
    filtered: [],
    pageLimit: 80,
    // filters
    query: '',
    operator: 'ALL',
    scheduledOnly: false,
    mappedOnly: false,
    sortBy: 'freq',
    // selection
    selectedRouteIdx: null,
    selectedStopIdx: null,
    hoverInfo: null,
    // layers & theme
    layers: { routes: true, buses: true, stops: true, colorByFreq: false },
    theme: 'dark',
    // clock (minutes since midnight IST)
    simMin: 8 * 60,
    playing: true,
    speed: 45, // sim minutes per real minute -> actually sim sec per real sec
    // viewport camera in lon/lat
    cam: { cx: 76.5, cy: 19.0, zoom: 1.0 },
    drag: null,
  };

  // Indexes built on load
  let routesByFromStop = new Map();
  let routesByToStop = new Map();
  let shapeCumLen = []; // cumulative arc lengths per shape for smooth bus interpolation

  // Helpers
  const fmtTime = (min) => {
    const m = ((Math.floor(min) % 1440) + 1440) % 1440;
    return `${String(Math.floor(m / 60)).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`;
  };
  const fmtDur = (min) => {
    if (!min) return '—';
    const h = Math.floor(min / 60);
    const m = Math.round(min % 60);
    return h ? `${h}h ${String(m).padStart(2, '0')}m` : `${m}m`;
  };
  const esc = (s) => String(s || '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  // Projection (equirectangular scaled by cos(19 deg))
  const COS_LAT = Math.cos(19.0 * Math.PI / 180);
  const canvas = $('mapCanvas');
  const ctx = canvas.getContext('2d');
  let W = 800, H = 600, DPR = 1;

  function baseScale() {
    // Fit Maharashtra (~8.6 lon * cos19 by ~6.9 lat) nicely
    const spanX = 8.8 * COS_LAT;
    const spanY = 7.2;
    return Math.min((W - 40) / spanX, (H - 80) / spanY);
  }

  function project(lat, lon) {
    const s = baseScale() * state.cam.zoom;
    const x = W * 0.5 + (lon - state.cam.cx) * COS_LAT * s;
    const y = H * 0.5 - (lat - state.cam.cy) * s;
    return [x, y];
  }

  function unproject(x, y) {
    const s = baseScale() * state.cam.zoom;
    const lon = state.cam.cx + (x - W * 0.5) / (COS_LAT * s);
    const lat = state.cam.cy - (y - H * 0.5) / s;
    return [lat, lon];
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

  // Precompute cumulative lengths on shapes so buses glide at uniform speed along real roads
  function precomputeShapes() {
    shapeCumLen = state.shapes.map((flat) => {
      const n = flat.length >> 1;
      const cum = new Float32Array(n);
      let acc = 0;
      for (let i = 1; i < n; i++) {
        const dlat = flat[i * 2] - flat[(i - 1) * 2];
        const dlon = (flat[i * 2 + 1] - flat[(i - 1) * 2 + 1]) * COS_LAT;
        acc += Math.hypot(dlat, dlon);
        cum[i] = acc;
      }
      return cum;
    });
  }

  function sampleShape(shIdx, frac) {
    const flat = state.shapes[shIdx];
    const cum = shapeCumLen[shIdx];
    if (!flat || !cum || cum.length < 2) return null;
    const total = cum[cum.length - 1];
    if (total <= 0) return [flat[0], flat[1]];
    const target = Math.max(0, Math.min(1, frac)) * total;
    // Binary search
    let lo = 0, hi = cum.length - 1;
    while (lo + 1 < hi) {
      const mid = (lo + hi) >> 1;
      if (cum[mid] <= target) lo = mid;
      else hi = mid;
    }
    const seg = cum[hi] - cum[lo];
    const k = seg > 0 ? (target - cum[lo]) / seg : 0;
    const lat = flat[lo * 2] + (flat[hi * 2] - flat[lo * 2]) * k;
    const lon = flat[lo * 2 + 1] + (flat[hi * 2 + 1] - flat[lo * 2 + 1]) * k;
    return [lat, lon];
  }

  function activeBusesForRoute(r, nowMin) {
    if (!r.d || !r.d.length || !r.dur || r.sh == null) return [];
    const dur = Math.max(12, r.dur);
    const out = [];
    for (let i = 0; i < r.d.length; i++) {
      let elapsed = nowMin - r.d[i];
      if (elapsed < 0) elapsed += 1440;
      if (elapsed >= 0 && elapsed <= dur) {
        out.push({ dep: r.d[i], frac: elapsed / dur, etaMin: Math.max(0, dur - elapsed) });
      }
    }
    return out;
  }

  // Filtering & Sorting
  function applyFilters() {
    const tokens = state.query.trim().toLowerCase().split(/\s+/).filter(Boolean);
    const op = state.operator;
    const schedOnly = state.scheduledOnly;
    const mapOnly = state.mappedOnly;
    const stopIdx = state.selectedStopIdx;

    const out = [];
    for (let i = 0; i < state.routes.length; i++) {
      const r = state.routes[i];
      if (op !== 'ALL' && r.o !== op) continue;
      if (schedOnly && r.n <= 0) continue;
      if (mapOnly && r.sh == null) continue;
      if (stopIdx !== null && r.fi !== stopIdx && r.ti !== stopIdx) continue;
      if (tokens.length) {
        const hay = r._hay;
        let ok = true;
        for (let j = 0; j < tokens.length; j++) {
          if (!hay.includes(tokens[j])) { ok = false; break; }
        }
        if (!ok) continue;
      }
      out.push(r);
    }

    const s = state.sortBy;
    out.sort((a, b) => {
      if (s === 'freq') return (b.n - a.n) || ((b.km || 0) - (a.km || 0));
      if (s === 'dist') return ((b.km || 0) - (a.km || 0)) || (b.n - a.n);
      if (s === 'dur') return ((b.dur || 0) - (a.dur || 0)) || (b.n - a.n);
      if (s === 'first') return ((a.d[0] ?? 9999) - (b.d[0] ?? 9999)) || (b.n - a.n);
      return a.f.localeCompare(b.f) || a.t.localeCompare(b.t);
    });

    state.filtered = out;
    state.pageLimit = 80;
    renderRouteList();
    updateKPIs();
    updateSelectionBanner();
  }

  function updateKPIs() {
    const list = state.filtered;
    let trips = 0, mapped = 0, sched = 0, activeNow = 0;
    const dists = [], durs = [], hws = [], spds = [];
    const nowMin = state.simMin;

    for (let i = 0; i < list.length; i++) {
      const r = list[i];
      trips += r.n;
      if (r.n > 0) sched++;
      if (r.sh != null) mapped++;
      if (r.km) dists.push(r.km);
      if (r.dur) durs.push(r.dur);
      if (r.hw) hws.push(r.hw);
      if (r.spd && r.spd < 110) spds.push(r.spd);
      if (r.sh != null && r.dur && r.d.length) {
        activeNow += activeBusesForRoute(r, nowMin).length;
      }
    }

    dists.sort((a, b) => a - b);
    durs.sort((a, b) => a - b);
    spds.sort((a, b) => a - b);

    const medDist = dists.length ? dists[dists.length >> 1] : null;
    const medDur = durs.length ? durs[durs.length >> 1] : null;
    const medSpd = spds.length ? spds[spds.length >> 1] : null;
    const avgHw = hws.length ? Math.round(hws.reduce((a, b) => a + b, 0) / hws.length) : null;

    $('kRoutes').textContent = list.length.toLocaleString();
    $('kRoutesSub').textContent = `${mapped.toLocaleString()} mapped · ${sched.toLocaleString()} scheduled`;
    $('kActive').textContent = activeNow.toLocaleString();
    $('kActiveSub').textContent = `in motion at ${fmtTime(nowMin)} IST`;
    $('kTrips').textContent = trips.toLocaleString();
    $('kTripsSub').textContent = state.selectedStopIdx !== null
      ? `touching ${state.stops[state.selectedStopIdx][1]}`
      : `peak 08:00 · ${state.data.meta.hourly_departures[8].toLocaleString()}/hr`;
    $('kDist').textContent = medDist != null ? `${medDist.toFixed(1)} km` : '—';
    $('kDistSub').textContent = dists.length ? `max ${dists[dists.length - 1].toFixed(0)} km` : 'no distance data';
    $('kDur').textContent = fmtDur(medDur);
    $('kDurSub').textContent = medSpd != null ? `median ~${medSpd.toFixed(0)} km/h` : '—';
    $('kHw').textContent = avgHw != null ? `${avgHw} min` : '—';
    $('kHwSub').textContent = `${hws.length.toLocaleString()} multi-trip routes`;
  }

  function renderRouteList() {
    const list = state.filtered;
    const box = $('routeList');
    $('listCount').textContent = `${list.length.toLocaleString()} route${list.length === 1 ? '' : 's'}`;

    const slice = list.slice(0, state.pageLimit);
    const html = slice.map((r) => {
      const sel = state.selectedRouteIdx === r._idx ? ' selected' : '';
      const first = r.d.length ? fmtTime(r.d[0]) : '';
      const last = r.d.length ? fmtTime(r.d[r.d.length - 1]) : '';
      const span = first ? `${first}–${last}` : 'no timetable';
      const refTxt = r.r ? `<span class="muted">${esc(r.r)}</span> · ` : '';
      return `<div class="r-row${sel}" data-ridx="${r._idx}">
        <div class="r-top">
          <div class="r-title">${refTxt}${esc(r.f)} → ${esc(r.t)}</div>
          <span class="op-badge ${esc(r.o)}">${esc(r.o)}</span>
        </div>
        <div class="r-metrics">
          <span><b>${r.n ? r.n + '/day' : 'unscheduled'}</b></span>
          <span>${span}</span>
          ${r.dur ? `<span>${fmtDur(r.dur)}</span>` : ''}
          ${r.km ? `<span>${r.km} km</span>` : ''}
          ${r.hw ? `<span>~${r.hw}m hw</span>` : ''}
        </div>
      </div>`;
    }).join('');
    box.innerHTML = html || '<div class="empty-state"><b>No routes match this filter</b><p>Clear search or widen operator toggles.</p></div>';

    const pager = $('pager');
    if (list.length > state.pageLimit) {
      pager.hidden = false;
      $('btnMore').textContent = `Load more (${list.length - state.pageLimit} remaining)`;
    } else {
      pager.hidden = true;
    }
  }

  function switchTab(tab) {
    document.querySelectorAll('#panelTabs button').forEach((b) => b.classList.toggle('active', b.dataset.tab === tab));
    ['routes', 'inspect', 'analytics'].forEach((t) => { $(`pane-${t}`).hidden = t !== tab; });
  }

  function updateSelectionBanner() {
    const b = $('selBanner');
    const clearBtn = $('btnClearSel');
    if (state.selectedRouteIdx !== null) {
      const r = state.routes[state.selectedRouteIdx];
      b.innerHTML = `<span><b>${esc(r.o)}</b> ${esc(r.f)} → ${esc(r.t)} (${r.n || 0}/day)</span><button id="bannerClear">✕</button>`;
      b.hidden = false;
      clearBtn.hidden = false;
      $('bannerClear').onclick = clearSelection;
    } else if (state.selectedStopIdx !== null) {
      const st = state.stops[state.selectedStopIdx];
      b.innerHTML = `<span><b>Hub:</b> ${esc(st[1])} (${st[4]} out · ${st[5]} in · ${st[6]} dep/day)</span><button id="bannerClear">✕</button>`;
      b.hidden = false;
      clearBtn.hidden = false;
      $('bannerClear').onclick = clearSelection;
    } else {
      b.hidden = true;
      clearBtn.hidden = true;
    }
  }

  function clearSelection() {
    state.selectedRouteIdx = null;
    state.selectedStopIdx = null;
    applyFilters();
    $('inspectBody').innerHTML = `<div class="empty-state"><b>Click any bus stand or highway corridor on the map</b><p>Inspect full departure timetables, live next-bus countdowns, headway gaps, highway distance, implied speed, and all radiating routes from any of the 1,065 bus stands.</p></div>`;
  }

  function selectRoute(rIdx, focusOnMap = true) {
    state.selectedRouteIdx = rIdx;
    const r = state.routes[rIdx];
    if (!r) return;
    if (focusOnMap && r.sh != null) {
      const flat = state.shapes[r.sh];
      let minLat = 90, maxLat = -90, minLon = 180, maxLon = -180;
      for (let i = 0; i < flat.length; i += 2) {
        if (flat[i] < minLat) minLat = flat[i];
        if (flat[i] > maxLat) maxLat = flat[i];
        if (flat[i + 1] < minLon) minLon = flat[i + 1];
        if (flat[i + 1] > maxLon) maxLon = flat[i + 1];
      }
      fitBox({ minLat: minLat - 0.18, maxLat: maxLat + 0.18, minLon: minLon - 0.22, maxLon: maxLon + 0.22 });
    }
    renderRouteList();
    updateSelectionBanner();
    renderRouteInspector(r);
    switchTab('inspect');
  }

  function selectStop(sIdx, focusOnMap = true) {
    state.selectedStopIdx = sIdx;
    state.selectedRouteIdx = null;
    const st = state.stops[sIdx];
    if (!st) return;
    if (focusOnMap) {
      fitBox({ minLat: st[2] - 0.9, maxLat: st[2] + 0.9, minLon: st[3] - 1.1, maxLon: st[3] + 1.1 });
    }
    applyFilters();
    renderStopInspector(sIdx);
    switchTab('inspect');
  }

  function renderRouteInspector(r) {
    const nowMin = state.simMin;
    const active = activeBusesForRoute(r, nowMin);
    const activeSet = new Set(active.map((a) => a.dep));

    // Find next departure
    let nextDep = null;
    for (let i = 0; i < r.d.length; i++) {
      if (r.d[i] >= nowMin) { nextDep = r.d[i]; break; }
    }
    if (nextDep === null && r.d.length) nextDep = r.d[0];
    const waitMin = nextDep !== null ? ((nextDep - nowMin + 1440) % 1440) : null;

    // Headway min/avg/max & span
    let hwMin = null, hwMax = null;
    if (r.d.length >= 2) {
      const gaps = [];
      for (let i = 1; i < r.d.length; i++) if (r.d[i] > r.d[i - 1]) gaps.push(r.d[i] - r.d[i - 1]);
      if (gaps.length) { hwMin = Math.min(...gaps); hwMax = Math.max(...gaps); }
    }
    const spanMin = r.d.length >= 2 ? (r.d[r.d.length - 1] - r.d[0]) : 0;

    // Reverse corridor lookup
    const rev = state.routes.find((x) => x.o === r.o && x.f === r.t && x.t === r.f);

    const depHtml = r.d.length
      ? r.d.map((m) => {
          const cls = activeSet.has(m) ? ' live' : (m === nextDep ? ' next' : '');
          return `<span class="dep-pill${cls}" data-jump-min="${m}" title="Jump clock to ${fmtTime(m)}">${fmtTime(m)}</span>`;
        }).join('')
      : '<span class="muted">No scheduled departure times in source (OSM route relation).</span>';

    const fareStr = r.fm ? (r.fx && r.fx !== r.fm ? `₹${Math.round(r.fm)}–₹${Math.round(r.fx)}` : `₹${Math.round(r.fm)}`) : '—';

    $('inspectBody').innerHTML = `
      <div class="card">
        <div class="card-h">
          <span class="op-badge ${esc(r.o)}">${esc(r.o)} · ${r.k === 'g' ? 'GOVT' : 'PRIVATE'}</span>
          ${r.r ? `<span class="mono muted">${esc(r.r)}</span>` : ''}
        </div>
        <h3>${esc(r.f)} → ${esc(r.t)}</h3>
        ${r.v && r.v.length ? `<div class="muted" style="font-size:12px"><b>Via:</b> ${esc(r.v.join(' · '))}</div>` : ''}
        <div class="stat-grid">
          <div class="stat-cell"><span>DAILY TRIPS</span><b>${r.n || '—'}</b></div>
          <div class="stat-cell"><span>NEXT BUS (${fmtTime(nowMin)})</span><b>${nextDep !== null ? `${fmtTime(nextDep)} (in ${fmtDur(waitMin)})` : '—'}</b></div>
          <div class="stat-cell"><span>HIGHWAY DISTANCE</span><b>${r.km ? `${r.km} km` : '—'}</b></div>
          <div class="stat-cell"><span>DURATION / SPEED</span><b>${fmtDur(r.dur)}${r.spd ? ` · ${r.spd} km/h` : ''}</b></div>
          <div class="stat-cell"><span>HEADWAY (AVG / MIN–MAX)</span><b>${r.hw ? `${r.hw}m (${hwMin}–${hwMax}m)` : '—'}</b></div>
          <div class="stat-cell"><span>SERVICE SPAN / FARE</span><b>${spanMin ? fmtDur(spanMin) : '—'} · ${fareStr}</b></div>
        </div>
        <div style="display:flex;flex-wrap:wrap;gap:6px;margin-top:2px;">
          ${r.fi != null ? `<button class="pill-btn" data-open-stop="${r.fi}">Origin Hub: ${esc(r.f)}</button>` : ''}
          ${r.ti != null ? `<button class="pill-btn" data-open-stop="${r.ti}">Dest Hub: ${esc(r.t)}</button>` : ''}
          ${rev ? `<button class="pill-btn accent" data-open-route="${rev._idx}">⇄ Reverse (${rev.n}/day)</button>` : ''}
        </div>
      </div>

      <div class="card">
        <div class="card-h">
          <span class="sec-lbl">Full Departure Timetable (${r.d.length} times)</span>
          <span class="mono muted" style="font-size:10.5px">${active.length} en route now</span>
        </div>
        <div class="dep-grid">${depHtml}</div>
        <div class="muted" style="font-size:11px">Amber = currently en route · Teal = next departure. Click any time to set the IST clock.</div>
      </div>

      <div class="card">
        <span class="sec-lbl">Provenance</span>
        <div class="mono muted" style="font-size:11px">UID: ${esc(r.u)} · Source: ${esc(r.src)}</div>
      </div>
    `;

    $('inspectBody').querySelectorAll('[data-jump-min]').forEach((el) => {
      el.onclick = () => { state.simMin = Number(el.dataset.jumpMin); syncClockUI(); renderRouteInspector(r); };
    });
    $('inspectBody').querySelectorAll('[data-open-stop]').forEach((el) => {
      el.onclick = () => selectStop(Number(el.dataset.openStop), true);
    });
    $('inspectBody').querySelectorAll('[data-open-route]').forEach((el) => {
      el.onclick = () => selectRoute(Number(el.dataset.openRoute), true);
    });
  }

  function renderStopInspector(sIdx) {
    const st = state.stops[sIdx];
    const outRoutes = (routesByFromStop.get(sIdx) || []).slice().sort((a, b) => b.n - a.n);
    const inRoutes = (routesByToStop.get(sIdx) || []).slice().sort((a, b) => b.n - a.n);

    // Build 24h departure histogram & next-departures board
    const hrs = new Array(24).fill(0);
    const upcoming = [];
    const nowMin = state.simMin;

    for (const r of outRoutes) {
      for (const m of r.d) {
        hrs[Math.floor(m / 60) % 24]++;
        const wait = (m - nowMin + 1440) % 1440;
        upcoming.push({ wait, dep: m, r });
      }
    }
    upcoming.sort((a, b) => a.wait - b.wait);
    const maxH = Math.max(1, ...hrs);
    const barsHtml = hrs.map((c, h) =>
      `<div class="mbar" style="height:${Math.max(3, Math.round((c / maxH) * 100))}%" title="${String(h).padStart(2, '0')}:00 — ${c} departures"></div>`
    ).join('');

    const nextRows = upcoming.slice(0, 14).map((u) => `
      <tr class="clickable" data-open-route="${u.r._idx}">
        <td class="mono"><b>${fmtTime(u.dep)}</b></td>
        <td>${esc(u.r.t)}</td>
        <td class="num">${fmtDur(u.r.dur)}</td>
        <td class="num muted">in ${fmtDur(u.wait)}</td>
      </tr>`).join('');

    const topDestRows = outRoutes.slice(0, 15).map((r) => `
      <tr class="clickable" data-open-route="${r._idx}">
        <td>${esc(r.t)}</td>
        <td class="num"><b>${r.n || '—'}</b></td>
        <td class="num">${r.km ? r.km + ' km' : '—'}</td>
        <td class="num">${r.hw ? r.hw + 'm' : '—'}</td>
      </tr>`).join('');

    $('inspectBody').innerHTML = `
      <div class="card">
        <div class="card-h">
          <span class="sec-lbl">BUS STAND / HUB</span>
          <span class="mono muted" style="font-size:11px">${st[2].toFixed(3)}°N, ${st[3].toFixed(3)}°E</span>
        </div>
        <h3>${esc(st[1])}</h3>
        <div class="stat-grid">
          <div class="stat-cell"><span>OUTGOING ROUTES</span><b>${st[4]}</b></div>
          <div class="stat-cell"><span>INCOMING ROUTES</span><b>${st[5]}</b></div>
          <div class="stat-cell"><span>DAILY DEPARTURES</span><b>${st[6].toLocaleString()}</b></div>
          <div class="stat-cell"><span>PEAK HOUR</span><b>${st[7] >= 0 ? `${String(st[7]).padStart(2, '0')}:00 (${hrs[st[7]]}/hr)` : '—'}</b></div>
        </div>
        <div>
          <span class="sec-lbl">24h Departure Profile (00–23 IST)</span>
          <div class="mini-bars">${barsHtml}</div>
        </div>
      </div>

      ${upcoming.length ? `
      <div class="card">
        <span class="sec-lbl">Live Departure Board (from ${fmtTime(nowMin)} IST)</span>
        <table class="rank-table">
          <thead><tr><th>Dep</th><th>Destination</th><th class="num">Dur</th><th class="num">Wait</th></tr></thead>
          <tbody>${nextRows}</tbody>
        </table>
      </div>` : ''}

      <div class="card">
        <span class="sec-lbl">Top Outgoing Corridors (${outRoutes.length} total · ${inRoutes.length} incoming)</span>
        <table class="rank-table">
          <thead><tr><th>Destination</th><th class="num">Trips</th><th class="num">Dist</th><th class="num">Hw</th></tr></thead>
          <tbody>${topDestRows || '<tr><td colspan="4" class="muted">No outgoing routes</td></tr>'}</tbody>
        </table>
      </div>
    `;

    $('inspectBody').querySelectorAll('[data-open-route]').forEach((el) => {
      el.onclick = () => selectRoute(Number(el.dataset.openRoute), true);
    });
  }

  function renderAnalytics() {
    const meta = state.data.meta;
    const opRows = Object.entries(meta.operators).map(([code, st]) => `
      <tr class="clickable" data-filter-op="${esc(code)}">
        <td><span class="op-badge ${esc(code)}">${esc(code)}</span></td>
        <td class="num">${st.routes.toLocaleString()}</td>
        <td class="num">${st.scheduled.toLocaleString()}</td>
        <td class="num"><b>${st.trips.toLocaleString()}</b></td>
      </tr>`).join('');

    const topHubs = state.stops
      .map((st, idx) => ({ st, idx }))
      .filter((x) => x.st[6] > 0)
      .sort((a, b) => b.st[6] - a.st[6])
      .slice(0, 18);

    const hubRows = topHubs.map(({ st, idx }) => `
      <tr class="clickable" data-open-stop="${idx}">
        <td>${esc(st[1])}</td>
        <td class="num">${st[4]}</td>
        <td class="num"><b>${st[6].toLocaleString()}</b></td>
        <td class="num muted">${st[7] >= 0 ? String(st[7]).padStart(2, '0') + 'h' : '—'}</td>
      </tr>`).join('');

    const topFreq = state.routes
      .filter((r) => r.n > 0)
      .slice()
      .sort((a, b) => b.n - a.n)
      .slice(0, 15);

    const freqRows = topFreq.map((r) => `
      <tr class="clickable" data-open-route="${r._idx}">
        <td>${esc(r.f)} → ${esc(r.t)}</td>
        <td class="num"><b>${r.n}</b></td>
        <td class="num">${r.hw ? r.hw + 'm' : '—'}</td>
        <td class="num">${r.km ? Math.round(r.km) + 'km' : '—'}</td>
      </tr>`).join('');

    // Distance buckets
    const buckets = [
      ['0–50 km', 0, 50], ['50–100 km', 50, 100], ['100–200 km', 100, 200],
      ['200–350 km', 200, 350], ['350–500 km', 350, 500], ['500+ km', 500, 99999],
    ];
    const bCounts = buckets.map(([lbl, lo, hi]) => [
      lbl,
      state.routes.filter((r) => r.km != null && r.km >= lo && r.km < hi).length,
    ]);
    const bMax = Math.max(1, ...bCounts.map((x) => x[1]));
    const distBars = bCounts.map(([lbl, c]) => `
      <div class="bar-row">
        <span>${lbl}</span>
        <div class="bar-track"><div class="bar-fill" style="width:${(c / bMax) * 100}%"></div></div>
        <span class="num">${c}</span>
      </div>`).join('');

    $('analyticsBody').innerHTML = `
      <div class="card">
        <span class="sec-lbl">Operators (click to filter)</span>
        <table class="rank-table">
          <thead><tr><th>Operator</th><th class="num">Routes</th><th class="num">Sched</th><th class="num">Trips/d</th></tr></thead>
          <tbody>${opRows}</tbody>
        </table>
      </div>

      <div class="card">
        <span class="sec-lbl">Highway Distance Distribution</span>
        ${distBars}
      </div>

      <div class="card">
        <span class="sec-lbl">Busiest Bus Stands (click to focus)</span>
        <table class="rank-table">
          <thead><tr><th>Bus Stand</th><th class="num">Routes</th><th class="num">Dep/d</th><th class="num">Peak</th></tr></thead>
          <tbody>${hubRows}</tbody>
        </table>
      </div>

      <div class="card">
        <span class="sec-lbl">Highest-Frequency Corridors</span>
        <table class="rank-table">
          <thead><tr><th>Corridor</th><th class="num">Trips</th><th class="num">Hw</th><th class="num">Dist</th></tr></thead>
          <tbody>${freqRows}</tbody>
        </table>
      </div>
    `;

    $('analyticsBody').querySelectorAll('[data-filter-op]').forEach((el) => {
      el.onclick = () => {
        state.operator = el.dataset.filterOp;
        syncOpChips();
        applyFilters();
        switchTab('routes');
      };
    });
    $('analyticsBody').querySelectorAll('[data-open-stop]').forEach((el) => {
      el.onclick = () => selectStop(Number(el.dataset.openStop), true);
    });
    $('analyticsBody').querySelectorAll('[data-open-route]').forEach((el) => {
      el.onclick = () => selectRoute(Number(el.dataset.openRoute), true);
    });
  }

  // Canvas Rendering
  function cssVar(name) {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  }

  function freqColor(n, dark) {
    if (n >= 20) return dark ? '#F43F5E' : '#BE123C';
    if (n >= 10) return dark ? '#F59E0B' : '#C0553A';
    if (n >= 4) return dark ? '#2DD4BF' : '#1A6B6D';
    return dark ? '#64748B' : '#7C8791';
  }

  function renderMap() {
    if (!state.data) return;
    const dark = state.theme === 'dark';
    const cLand = cssVar('--land');
    const cLandStroke = cssVar('--land-stroke');
    const cSea = cssVar('--sea');
    const cGrid = cssVar('--grid');
    const cMsrtc = cssVar('--c-msrtc');
    const cPriv = cssVar('--c-priv');
    const cMuni = cssVar('--c-muni');
    const cAccent = cssVar('--accent');
    const cBus = cssVar('--c-bus');
    const cInk = cssVar('--ink');

    ctx.fillStyle = cSea;
    ctx.fillRect(0, 0, W, H);

    // Subtle lat/lon graticule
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

    // Maharashtra state outline
    if (state.outline.length) {
      ctx.beginPath();
      for (let i = 0; i < state.outline.length; i++) {
        const [x, y] = project(state.outline[i][0], state.outline[i][1]);
        if (i === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }
      ctx.closePath();
      ctx.fillStyle = cLand;
      ctx.fill();
      ctx.strokeStyle = cLandStroke;
      ctx.lineWidth = 1.25;
      ctx.stroke();
    }

    const hasSelRoute = state.selectedRouteIdx !== null;
    const list = state.filtered;

    // 1. Corridors layer
    if (state.layers.routes) {
      ctx.lineCap = 'round';
      ctx.lineJoin = 'round';
      for (let i = 0; i < list.length; i++) {
        const r = list[i];
        if (r.sh == null) continue;
        if (hasSelRoute && r._idx === state.selectedRouteIdx) continue; // draw selected on top
        const flat = state.shapes[r.sh];
        if (!flat || flat.length < 4) continue;

        let alpha = hasSelRoute ? 0.06 : Math.min(0.62, 0.11 + Math.log1p(r.n) * 0.12);
        let lw = hasSelRoute ? 0.8 : Math.min(2.8, 0.65 + Math.log1p(r.n) * 0.42);
        if (state.selectedStopIdx !== null) {
          alpha = Math.min(0.85, 0.25 + Math.log1p(r.n) * 0.16);
          lw = Math.min(3.2, 1.0 + Math.log1p(r.n) * 0.48);
        }

        ctx.strokeStyle = state.layers.colorByFreq
          ? freqColor(r.n, dark)
          : (r.o === 'MSRTC' ? cMsrtc : r.o === 'ZINGBUS' ? cPriv : cMuni);
        ctx.globalAlpha = alpha;
        ctx.lineWidth = lw;
        ctx.beginPath();
        for (let k = 0; k < flat.length; k += 2) {
          const [x, y] = project(flat[k], flat[k + 1]);
          if (k === 0) ctx.moveTo(x, y);
          else ctx.lineTo(x, y);
        }
        ctx.stroke();
      }
      ctx.globalAlpha = 1;
    }

    // Highlighted selected route
    if (hasSelRoute) {
      const r = state.routes[state.selectedRouteIdx];
      if (r && r.sh != null) {
        const flat = state.shapes[r.sh];
        ctx.save();
        ctx.lineCap = 'round';
        ctx.lineJoin = 'round';
        ctx.strokeStyle = cAccent;
        ctx.globalAlpha = 0.28;
        ctx.lineWidth = 8;
        ctx.beginPath();
        for (let k = 0; k < flat.length; k += 2) {
          const [x, y] = project(flat[k], flat[k + 1]);
          if (k === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
        }
        ctx.stroke();
        ctx.globalAlpha = 1;
        ctx.lineWidth = 3;
        ctx.stroke();
        ctx.restore();
      }
    }

    // 2. Stops layer
    if (state.layers.stops) {
      const minDepForLabel = state.cam.zoom > 3.5 ? 20 : state.cam.zoom > 1.8 ? 90 : 240;
      const drawnLabels = [];
      ctx.font = '600 10.5px "Plus Jakarta Sans", sans-serif';

      for (let i = 0; i < state.stops.length; i++) {
        const st = state.stops[i];
        const [x, y] = project(st[2], st[3]);
        if (x < -12 || x > W + 12 || y < -12 || y > H + 12) continue;

        const isSel = i === state.selectedStopIdx
          || (hasSelRoute && (state.routes[state.selectedRouteIdx].fi === i || state.routes[state.selectedRouteIdx].ti === i));
        const rad = isSel ? 5.5 : Math.min(5.2, 1.4 + Math.log1p(st[6]) * 0.52);

        ctx.beginPath();
        ctx.arc(x, y, rad, 0, Math.PI * 2);
        ctx.fillStyle = isSel ? cAccent : (st[6] >= 150 ? cInk : (dark ? '#7C90A6' : '#5F6C77'));
        ctx.globalAlpha = isSel ? 1 : (hasSelRoute ? 0.22 : (st[6] >= 100 ? 0.85 : 0.45));
        ctx.fill();

        if (isSel || st[6] >= minDepForLabel) {
          // Simple collision avoidance for crisp minimalism
          let clash = false;
          if (!isSel) {
            for (let j = 0; j < drawnLabels.length; j++) {
              if (Math.abs(drawnLabels[j][0] - x) < 62 && Math.abs(drawnLabels[j][1] - y) < 14) {
                clash = true; break;
              }
            }
          }
          if (!clash) {
            drawnLabels.push([x, y]);
            ctx.globalAlpha = isSel ? 1 : (hasSelRoute ? 0.35 : 0.92);
            ctx.lineWidth = 3;
            ctx.strokeStyle = dark ? 'rgba(8, 13, 19, 0.85)' : 'rgba(242, 239, 232, 0.9)';
            ctx.strokeText(st[1], x + rad + 4, y + 3.5);
            ctx.fillStyle = isSel ? cAccent : cInk;
            ctx.fillText(st[1], x + rad + 4, y + 3.5);
          }
        }
      }
      ctx.globalAlpha = 1;
    }

    // 3. Live moving buses along road-snapped shapes
    if (state.layers.buses) {
      const nowMin = state.simMin;
      const drawList = hasSelRoute ? [state.routes[state.selectedRouteIdx]] : list;
      for (let i = 0; i < drawList.length; i++) {
        const r = drawList[i];
        if (r.sh == null || !r.dur || !r.d.length) continue;
        const buses = activeBusesForRoute(r, nowMin);
        for (let b = 0; b < buses.length; b++) {
          const pt = sampleShape(r.sh, buses[b].frac);
          if (!pt) continue;
          const [x, y] = project(pt[0], pt[1]);
          if (x < -8 || x > W + 8 || y < -8 || y > H + 8) continue;
          ctx.beginPath();
          ctx.arc(x, y, hasSelRoute ? 4.4 : 2.3, 0, Math.PI * 2);
          ctx.fillStyle = hasSelRoute ? cAccent : (r.o === 'ZINGBUS' ? cPriv : cBus);
          ctx.globalAlpha = hasSelRoute ? 1 : 0.9;
          ctx.fill();
        }
      }
      ctx.globalAlpha = 1;
    }
  }

  // Hit-testing for hover & click
  function hitTest(mx, my) {
    // 1. Check nearest stop within 11px
    let bestStop = -1, bestDist = 11;
    if (state.layers.stops) {
      for (let i = 0; i < state.stops.length; i++) {
        const st = state.stops[i];
        const [x, y] = project(st[2], st[3]);
        const d = Math.hypot(mx - x, my - y);
        if (d < bestDist) { bestDist = d; bestStop = i; }
      }
    }
    if (bestStop !== -1) return { kind: 'stop', idx: bestStop };

    // 2. Check nearest corridor polyline within 7px (prioritize filtered routes)
    let bestRoute = -1, bestRDist = 7;
    if (state.layers.routes) {
      const list = state.filtered;
      for (let i = 0; i < list.length; i++) {
        const r = list[i];
        if (r.sh == null) continue;
        const flat = state.shapes[r.sh];
        for (let k = 0; k < flat.length - 2; k += 2) {
          const [x1, y1] = project(flat[k], flat[k + 1]);
          const [x2, y2] = project(flat[k + 2], flat[k + 3]);
          const dx = x2 - x1, dy = y2 - y1;
          const l2 = dx * dx + dy * dy;
          let t = l2 > 0 ? ((mx - x1) * dx + (my - y1) * dy) / l2 : 0;
          t = Math.max(0, Math.min(1, t));
          const d = Math.hypot(mx - (x1 + t * dx), my - (y1 + t * dy));
          if (d < bestRDist) { bestRDist = d; bestRoute = r._idx; }
        }
      }
    }
    if (bestRoute !== -1) return { kind: 'route', idx: bestRoute };
    return null;
  }

  // Pulse Bar & Clock UI
  function buildPulseBars() {
    const hrs = state.data.meta.hourly_departures;
    const maxH = Math.max(1, ...hrs);
    const peakHr = hrs.indexOf(maxH);
    $('pulseMeta').textContent = `Peak ${String(peakHr).padStart(2, '0')}:00 · ${maxH.toLocaleString()}/hr`;
    $('pulseBars').innerHTML = hrs.map((c, h) =>
      `<div class="pbar" data-hr="${h}" style="height:${Math.max(6, Math.round((c / maxH) * 100))}%" title="${String(h).padStart(2, '0')}:00 — ${c.toLocaleString()} departures"></div>`
    ).join('');
    $('pulseBars').querySelectorAll('.pbar').forEach((el) => {
      el.onclick = () => {
        state.simMin = Number(el.dataset.hr) * 60;
        syncClockUI();
      };
    });
  }

  function syncClockUI() {
    const m = Math.floor(state.simMin) % 1440;
    $('clockVal').textContent = fmtTime(m);
    $('timeSlider').value = String(m);
    const hr = Math.floor(m / 60);
    $('pulseBars').querySelectorAll('.pbar').forEach((el) => {
      el.classList.toggle('now', Number(el.dataset.hr) === hr);
    });
  }

  function syncOpChips() {
    $('opChips').querySelectorAll('.op-chip').forEach((b) => {
      b.classList.toggle('active', b.dataset.op === state.operator);
    });
  }

  function buildOpChips() {
    const ops = ['ALL', ...Object.keys(state.data.meta.operators)];
    $('opChips').innerHTML = ops.map((code) => {
      const cnt = code === 'ALL' ? state.routes.length : state.data.meta.operators[code].routes;
      return `<button class="op-chip${code === state.operator ? ' active' : ''}" data-op="${code}">${code} (${cnt})</button>`;
    }).join('');
    $('opChips').querySelectorAll('.op-chip').forEach((b) => {
      b.onclick = () => { state.operator = b.dataset.op; syncOpChips(); applyFilters(); };
    });
  }

  function wireEvents() {
    window.addEventListener('resize', resizeCanvas);

    // Clock controls
    $('btnPlay').onclick = () => {
      state.playing = !state.playing;
      $('btnPlay').textContent = state.playing ? 'Pause' : 'Play';
    };
    $('timeSlider').oninput = (e) => {
      state.simMin = Number(e.target.value);
      syncClockUI();
      updateKPIs();
    };
    $('speedSeg').querySelectorAll('button').forEach((b) => {
      b.onclick = () => {
        state.speed = Number(b.dataset.spd);
        $('speedSeg').querySelectorAll('button').forEach((x) => x.classList.toggle('active', x === b));
      };
    });

    // Theme & Guide
    $('btnTheme').onclick = () => {
      state.theme = state.theme === 'dark' ? 'light' : 'dark';
      document.documentElement.dataset.theme = state.theme;
    };
    const setGuide = (open) => { $('guideModal').hidden = !open; };
    $('btnGuide').onclick = () => setGuide(true);
    $('btnGuideClose').onclick = () => setGuide(false);
    $('guideModal').onclick = (e) => { if (e.target === $('guideModal')) setGuide(false); };

    // Keyboard shortcuts
    window.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') {
        if (!$('guideModal').hidden) setGuide(false);
        else clearSelection();
        return;
      }
      if (e.target.tagName === 'INPUT' || e.target.tagName === 'SELECT') return;
      if (e.key === ' ') { e.preventDefault(); $('btnPlay').click(); }
      else if (e.key === '?') setGuide($('guideModal').hidden);
    });

    // Map regions & layers
    $('regionChips').querySelectorAll('.chip').forEach((b) => {
      b.onclick = () => {
        fitBox(REGIONS[b.dataset.region]);
        $('regionChips').querySelectorAll('.chip').forEach((x) => x.classList.toggle('active', x === b));
      };
    });
    $('layerChips').querySelectorAll('.chip').forEach((b) => {
      b.onclick = () => {
        const k = b.dataset.layer;
        state.layers[k] = !state.layers[k];
        b.classList.toggle('active', state.layers[k]);
      };
    });

    $('btnZoomIn').onclick = () => { state.cam.zoom = Math.min(24, state.cam.zoom * 1.38); };
    $('btnZoomOut').onclick = () => { state.cam.zoom = Math.max(0.7, state.cam.zoom / 1.38); };
    $('btnZoomFit').onclick = () => fitBox(REGIONS.all);
    $('btnClearSel').onclick = clearSelection;

    // Pan, zoom, hover, click on canvas
    let moved = false;
    canvas.addEventListener('pointerdown', (e) => {
      canvas.setPointerCapture(e.pointerId);
      state.drag = { x: e.clientX, y: e.clientY, cx: state.cam.cx, cy: state.cam.cy };
      moved = false;
    });
    canvas.addEventListener('pointermove', (e) => {
      const rect = canvas.getBoundingClientRect();
      const mx = e.clientX - rect.left;
      const my = e.clientY - rect.top;
      if (state.drag) {
        const dx = e.clientX - state.drag.x;
        const dy = e.clientY - state.drag.y;
        if (Math.hypot(dx, dy) > 4) moved = true;
        const s = baseScale() * state.cam.zoom;
        state.cam.cx = state.drag.cx - dx / (COS_LAT * s);
        state.cam.cy = state.drag.cy + dy / s;
        $('mapTip').hidden = true;
        return;
      }
      const hit = hitTest(mx, my);
      const tip = $('mapTip');
      if (!hit) { tip.hidden = true; canvas.style.cursor = 'grab'; return; }
      canvas.style.cursor = 'pointer';
      if (hit.kind === 'stop') {
        const st = state.stops[hit.idx];
        tip.innerHTML = `<b>${esc(st[1])}</b><div class="t-sub">${st[4]} out · ${st[5]} in · ${st[6].toLocaleString()} dep/day</div>`;
      } else {
        const r = state.routes[hit.idx];
        tip.innerHTML = `<b>${esc(r.f)} → ${esc(r.t)}</b><div class="t-sub">${esc(r.o)} · ${r.n || 0}/day · ${fmtDur(r.dur)} · ${r.km || '—'} km</div>`;
      }
      tip.style.left = `${Math.min(W - 265, Math.max(10, mx + 14))}px`;
      tip.style.top = `${Math.min(H - 64, Math.max(10, my - 10))}px`;
      tip.hidden = false;
    });
    canvas.addEventListener('pointerup', (e) => {
      if (state.drag && !moved) {
        const rect = canvas.getBoundingClientRect();
        const hit = hitTest(e.clientX - rect.left, e.clientY - rect.top);
        if (hit && hit.kind === 'stop') selectStop(hit.idx, false);
        else if (hit && hit.kind === 'route') selectRoute(hit.idx, false);
      }
      state.drag = null;
    });
    canvas.addEventListener('wheel', (e) => {
      e.preventDefault();
      const rect = canvas.getBoundingClientRect();
      const mx = e.clientX - rect.left;
      const my = e.clientY - rect.top;
      const [lat0, lon0] = unproject(mx, my);
      const factor = e.deltaY < 0 ? 1.24 : 1 / 1.24;
      state.cam.zoom = Math.max(0.7, Math.min(24, state.cam.zoom * factor));
      const [lat1, lon1] = unproject(mx, my);
      state.cam.cx += lon0 - lon1;
      state.cam.cy += lat0 - lat1;
    }, { passive: false });

    // Side panel tabs & filters
    $('panelTabs').querySelectorAll('button').forEach((b) => {
      b.onclick = () => switchTab(b.dataset.tab);
    });
    $('searchInput').oninput = (e) => { state.query = e.target.value; applyFilters(); };
    $('chkSched').onchange = (e) => { state.scheduledOnly = e.target.checked; applyFilters(); };
    $('chkMapped').onchange = (e) => { state.mappedOnly = e.target.checked; applyFilters(); };
    $('sortSelect').onchange = (e) => { state.sortBy = e.target.value; applyFilters(); };
    $('btnMore').onclick = () => { state.pageLimit += 100; renderRouteList(); };
    $('routeList').onclick = (e) => {
      const row = e.target.closest('.r-row');
      if (row) selectRoute(Number(row.dataset.ridx), true);
    };
  }

  // Animation loop
  let lastTs = performance.now();
  let lastKpiTs = 0;

  function loop(ts) {
    const dt = Math.min(0.1, (ts - lastTs) / 1000);
    lastTs = ts;
    if (state.playing && state.data) {
      state.simMin = (state.simMin + (dt * state.speed) / 60) % 1440;
      if (ts - lastKpiTs > 750) {
        lastKpiTs = ts;
        syncClockUI();
        updateKPIs();
      }
    }
    renderMap();
    requestAnimationFrame(loop);
  }

  async function boot() {
    resizeCanvas();
    wireEvents();
    const res = await fetch('./data/mahabus_web.json');
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    state.data = data;
    state.stops = data.stops;
    state.shapes = data.shapes;
    state.outline = data.outline || [];
    state.routes = data.routes.map((r, idx) => {
      r._idx = idx;
      r._hay = `${r.o} ${r.r} ${r.f} ${r.t} ${(r.v || []).join(' ')}`.toLowerCase();
      if (r.fi != null) {
        if (!routesByFromStop.has(r.fi)) routesByFromStop.set(r.fi, []);
        routesByFromStop.get(r.fi).push(r);
      }
      if (r.ti != null) {
        if (!routesByToStop.has(r.ti)) routesByToStop.set(r.ti, []);
        routesByToStop.get(r.ti).push(r);
      }
      return r;
    });

    precomputeShapes();
    $('brandSub').textContent =
      `${data.meta.total_routes.toLocaleString()} routes · ${data.meta.total_stops.toLocaleString()} stops · ${data.meta.total_daily_trips.toLocaleString()} daily departures`;
    buildOpChips();
    buildPulseBars();
    fitBox(REGIONS.all);
    syncClockUI();
    applyFilters();
    renderAnalytics();
    requestAnimationFrame(loop);
  }

  boot().catch((err) => {
    $('brandSub').textContent = `Load error: ${err.message}`;
  });
})();

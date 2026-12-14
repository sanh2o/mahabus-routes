#!/usr/bin/env python3
"""Precompute EV bus transition analysis across all 3,884 MahaBus routes.

Reads:
  - web/data/mahabus_web.json

Writes:
  - web/data/mahabus_ev.json (compact per-route EV metrics, Ghat classification,
    4-phase 2026-2045 replacement assignments, hub swap candidates, and verified
    aggregate figures used by both /ev interactive map and /ev-paper monograph).
"""
from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB_DATA = ROOT / "web" / "data" / "mahabus_web.json"
OUT_PATH = ROOT / "web" / "data" / "mahabus_ev.json"

# Known Sahyadri / Western Ghats & hill-station towns in Maharashtra
GHAT_KEYWORDS = (
    "mahabaleshwar", "panchgani", "lonavala", "khandala", "igatpuri", "matheran",
    "amboli", "gaganbawda", "chiplun", "khed", "mahad", "bhor", "wai", "jawhar",
    "mokhada", "trimbak", "chikhaldara", "malshej", "tamhini", "karjat", "kasara",
    "khopoli", "poladpur", "dapoli", "guhagar", "ratnagiri", "rajapur", "lanja",
    "sangameshwar", "deorukh", "kankavli", "kudal", "sawantwadi", "malvan",
    "vengurla", "velhe", "mulshi", "junner", "junnar", "ambegaon", "bhimashankar",
    "saputara", "surgana", "peint", "peth", "toranmal", "melghat",
)

# Premium / high-revenue intercity anchor pairs (Mumbai-Pune, Pune-Nashik, Pune-Kolhapur, etc.)
PREMIUM_HUBS = {
    "mumbai", "mumbai central", "dadar", "borivali", "thane", "panvel", "kalyan",
    "pune", "swargate", "shivajinagar", "nashik", "kolhapur", "satara", "solapur",
    "chhatrapati sambhajinagar", "aurangabad", "shirdi", "nagpur", "amravati",
    "ahilyanagar", "ahmednagar", "goa", "panaji", "lonavala", "mahabaleshwar",
}


def norm(s: str) -> str:
    return (s or "").strip().lower()


def is_ghat_route(r: dict, shapes: list[list[float]], stops: list[list]) -> tuple[bool, str]:
    """Detect whether a route crosses the Western Ghats escarpment or serves hill terrain."""
    f_low, t_low = norm(r["f"]), norm(r["t"])
    via_low = " ".join(norm(v) for v in (r.get("v") or []))
    text = f"{f_low} {t_low} {via_low}"

    # Check coordinates crossing Konkan coastal strip (<73.52E) to Deccan Plateau (>73.70E)
    lons: list[float] = []
    lats: list[float] = []
    if r.get("sh") is not None:
        flat = shapes[r["sh"]]
        for i in range(0, len(flat), 2):
            lats.append(flat[i])
            lons.append(flat[i + 1])
    else:
        for idx_k in ("fi", "ti"):
            idx = r.get(idx_k)
            if idx is not None:
                lats.append(stops[idx][2])
                lons.append(stops[idx][3])

    if lons and lats:
        min_lon, max_lon = min(lons), max(lons)
        avg_lat = sum(lats) / len(lats)
        if 15.5 <= avg_lat <= 20.5 and min_lon < 73.50 and max_lon > 73.72:
            if avg_lat >= 19.35:
                return True, "Kasara / Thal Ghat"
            if avg_lat >= 18.55:
                return True, "Bor / Tamhini Ghat"
            if avg_lat >= 17.50:
                return True, "Varandha / Kumbharli Ghat"
            if avg_lat >= 16.50:
                return True, "Amba / Phonda Ghat"
            return True, "Amboli / Konkan Ghat"

    for kw in GHAT_KEYWORDS:
        if kw in text:
            return True, "Sahyadri / Hill Terrain"

    return False, ""


def estimate_buses_needed(r: dict) -> tuple[int, float]:
    """Estimate physical buses required for a directional corridor and km/bus/day."""
    n = int(r.get("n") or 0)
    km = float(r.get("km") or 0.0)
    dur = float(r.get("dur") or 0.0)
    deps = r.get("d") or []

    # Municipal unscheduled OSM routes (BEST/TMT/PMPML): standard urban duty proxy
    if n == 0:
        if r["o"] in ("BEST", "TMT", "PMPML", "MBMT"):
            # Conservative urban proxy: 2 buses/route, 195 km/bus/day (WRI India urban benchmark)
            return 2, 195.0
        return 1, 180.0

    # Peak concurrent buses on this directional route + return turnaround buffer
    cycle_min = max(45.0, dur * 1.15 + 25.0)
    if deps:
        max_conc = 1
        for m in deps:
            conc = 0
            for m2 in deps:
                el = (m - m2) % 1440
                if 0 <= el < cycle_min:
                    conc += 1
            if conc > max_conc:
                max_conc = conc
        # Share pool slightly across interlined depot schedules (0.85 factor, min 1)
        buses = max(1, math.ceil(max_conc * 0.9))
    else:
        buses = max(1, math.ceil((n * cycle_min) / 960.0))

    # Daily km per physical bus (assuming bus does outbound + return leg or interlined shift)
    eff_km = km if km > 0 else max(25.0, dur * 0.72)
    daily_route_km = n * eff_km
    km_per_bus = min(520.0, max(120.0, daily_route_km / buses))
    return buses, round(km_per_bus, 1)


def main() -> None:
    data = json.loads(WEB_DATA.read_text(encoding="utf-8"))
    routes = data["routes"]
    stops = data["stops"]
    shapes = data["shapes"]

    # Baseline 2026 & 2030 TCO constants (sourced from BNEF 2025/2026, WRI India, CESL/PM-eBus Sewa,
    # MSEDCL MYT 2025-26, MSRTC e-Shivneri & fuel-efficiency disclosures)
    # 12-year bus chassis life, 320 operating days/year
    LIFE_YEARS = 12
    OP_DAYS = 320

    # Per-route enriched EV records (aligned 1:1 with routes index)
    ev_rows: list[dict] = []
    phase_counts = Counter()
    phase_buses = Counter()
    phase_daily_km = Counter()
    ghat_count = 0
    ghat_buses = 0
    swap_hub_demand: dict[int, float] = defaultdict(float)

    for idx, r in enumerate(routes):
        op = r["o"]
        n = int(r.get("n") or 0)
        km = float(r.get("km") or 0.0)
        dur = float(r.get("dur") or 0.0)
        ghat, ghat_name = is_ghat_route(r, shapes, stops)
        buses, km_bus_day = estimate_buses_needed(r)

        f_low, t_low = norm(r["f"]), norm(r["t"])
        is_premium = (
            op == "ZINGBUS"
            or (f_low in PREMIUM_HUBS and t_low in PREMIUM_HUBS)
            or ("mumbai" in f_low and "pune" in t_low)
            or ("pune" in f_low and "mumbai" in t_low)
        )
        is_urban_muni = op in ("BEST", "TMT", "PMPML", "MBMT", "CHALO")

        # Predictability score (0..100): frequency, headway regularity, urban depot return, fixed corridor
        if is_urban_muni:
            pred = 84
            eff_km = 18.0
        else:
            eff_km = km if km > 0 else (dur * 0.72 if dur > 0 else 80.0)
            freq_pts = min(55, int(round(math.log1p(n) * 16.5)))
            span_pts = 20 if (len(r.get("d") or []) >= 4) else (10 if n >= 2 else 4)
            hub_pts = 15 if is_premium else 7
            ghat_pts = 10 if ghat else 0
            pred = min(100, freq_pts + span_pts + hub_pts + ghat_pts)

        # Range fit at 300 km nominal EV bus range (270 km usable @ 90% DoD)
        if is_urban_muni:
            range_band = "urban_depot"
        elif eff_km <= 140:
            range_band = "roundtrip_1chg"   # can do full round trip on one 300 km charge!
        elif eff_km <= 275:
            range_band = "oneway_depot"     # single charge one-way + depot/stand top-up
        elif eff_km <= 340:
            range_band = "midstop_20m"      # fits 300 km bus with 1x 20-min chai-stop charge or swap
        else:
            range_band = "long_haul"        # >340 km: needs highway swap or 2040 400+ km pack

        # Phase assignment (1..4 over 2026-2045)
        if is_urban_muni:
            phase = 1
            reason = "Urban depot-return duty cycle (proven GCC / PM-eBus Sewa model)"
        elif eff_km <= 295 and (n >= 10 or (is_premium and n >= 4) or (ghat and n >= 6)):
            phase = 1
            if ghat:
                reason = f"High-frequency Ghat corridor ({ghat_name}): regen braking + high utilization"
            elif is_premium:
                reason = "High-predictability intercity trunk (Mumbai-Pune e-Shivneri class)"
            else:
                reason = f"High-frequency trunk ({n} trips/day, {round(eff_km)} km): fastest CapEx payback"
        elif eff_km <= 300 and (n >= 3 or ghat):
            phase = 2
            reason = (
                f"2030 LFP inflection + daytime solar depot charging ({round(eff_km)} km"
                + (f", {ghat_name} regen bonus)" if ghat else ")")
            )
        elif eff_km <= 320:
            phase = 3
            reason = "Subsidized/low-frequency route: viable via 190 kWh pack + 20m halt charge, BaaS swap, or cascaded trunk packs"
        else:
            phase = 4
            reason = f"Long-haul ({round(eff_km)} km > 300 km range): Phase 4 highway swap / 420 km LMFP packs"

        # Compute baseline 2030 TCO (INR/km) for summary stats (interactive UI recalculates dynamically!)
        diesel_kmpl = 3.3 if ghat else 4.0
        diesel_fuel_km = 92.0 / diesel_kmpl
        diesel_maint_km = 11.8 if ghat else 9.6
        diesel_capex_km = 4800000.0 / (km_bus_day * OP_DAYS * LIFE_YEARS)  # 2030 diesel ₹48L
        diesel_tco_km = diesel_fuel_km + diesel_maint_km + diesel_capex_km

        ev_kwh_km = (1.15 * 0.82) if ghat else 1.12  # ~18% net regen credit on Ghat crossings
        ev_tariff = 5.4  # blended 2030 depot grid + daytime solar (₹4.3 solar / ₹7.5 grid)
        ev_energy_km = ev_kwh_km * ev_tariff
        ev_maint_km = 4.6
        ev_capex_2030 = 9600000.0 if phase <= 2 else (7800000.0 if phase == 3 else 11800000.0)
        ev_capex_km = ev_capex_2030 / (km_bus_day * OP_DAYS * LIFE_YEARS)
        ev_tco_km = ev_energy_km + ev_maint_km + ev_capex_km

        net_save_km = round(diesel_tco_km - ev_tco_km, 2)
        opex_save_km = round((diesel_fuel_km + diesel_maint_km) - (ev_energy_km + ev_maint_km), 2)
        capex_gap_lakh = round((ev_capex_2030 - 4800000.0) / 100000.0, 1)
        payback_yrs = round((ev_capex_2030 - 4800000.0) / max(1.0, opex_save_km * km_bus_day * OP_DAYS), 1)

        # EV suitability score (0-100)
        range_pts = {"urban_depot": 35, "roundtrip_1chg": 35, "oneway_depot": 30, "midstop_20m": 18, "long_haul": 6}[range_band]
        econ_pts = max(0, min(35, int(round((net_save_km + 4.0) * 2.2))))
        score = min(100, int(round(pred * 0.30 + range_pts + econ_pts)))

        phase_counts[phase] += 1
        phase_buses[phase] += buses
        daily_km_total = (n * eff_km) if n > 0 else (buses * km_bus_day)
        phase_daily_km[phase] += daily_km_total

        if ghat:
            ghat_count += 1
            ghat_buses += buses

        if eff_km >= 180 and r.get("fi") is not None:
            swap_hub_demand[r["fi"]] += daily_km_total
        if eff_km >= 180 and r.get("ti") is not None:
            swap_hub_demand[r["ti"]] += daily_km_total * 0.5

        ev_rows.append({
            "p": phase,          # 1..4
            "sc": score,         # 0..100 readiness score
            "pr": pred,          # 0..100 predictability
            "rb": range_band,    # range fit category
            "g": 1 if ghat else 0,
            "gn": ghat_name,
            "pm": 1 if is_premium else 0,
            "b": buses,          # estimated buses on route
            "kbd": km_bus_day,   # daily km per physical bus
            "dk": round(eff_km, 1),
            "dt": round(diesel_tco_km, 1),
            "et": round(ev_tco_km, 1),
            "ns": net_save_km,   # 2030 net TCO saving INR/km
            "pb": payback_yrs,   # simple OpEx payback years (2030)
            "rs": reason,
        })

    # Top Battery-Swap / Solar-Depot Hub Candidates
    top_swap_hubs = []
    for sidx, dkm in sorted(swap_hub_demand.items(), key=lambda x: -x[1])[:18]:
        st = stops[sidx]
        top_swap_hubs.append({
            "idx": sidx,
            "name": st[1],
            "lat": st[2],
            "lon": st[3],
            "out_routes": st[4],
            "daily_deps": st[6],
            "long_corridor_km_day": round(dkm),
        })

    # Summary statistics across phases
    phase_summary = []
    phase_meta = {
        1: ("Phase 1 (2026–2029)", "Immediate Win: Trunk, Ghat & Urban Depots"),
        2: ("Phase 2 (2030–2034)", "2030 LFP Inflection + Daytime Solar Charging"),
        3: ("Phase 3 (2035–2039)", "Subsidized Rural: Swapping, 20m Halts & 2nd-Life Packs"),
        4: ("Phase 4 (2040–2045)", "Long-Haul (>300 km): Highway Swap & Next-Gen LMFP"),
    }
    total_buses = sum(phase_buses.values())
    total_daily_km = sum(phase_daily_km.values())

    for p in (1, 2, 3, 4):
        dkm = phase_daily_km[p]
        ann_km = dkm * OP_DAYS
        # Side-effect diesel & CO2 (4.0 km/L avg, 2.68 kg CO2/L diesel; net ~60% CO2 reduction on India grid, ~85% on solar)
        ann_diesel_l = ann_km / 4.0
        phase_summary.append({
            "phase": p,
            "label": phase_meta[p][0],
            "title": phase_meta[p][1],
            "routes": phase_counts[p],
            "buses": phase_buses[p],
            "bus_share_pct": round(100.0 * phase_buses[p] / max(1, total_buses), 1),
            "daily_km": round(dkm),
            "km_share_pct": round(100.0 * dkm / max(1.0, total_daily_km), 1),
            "annual_diesel_million_l": round(ann_diesel_l / 1e6, 2),
        })

    payload = {
        "summary": {
            "total_routes": len(routes),
            "total_est_buses": total_buses,
            "total_daily_km": round(total_daily_km),
            "ghat_routes": ghat_count,
            "ghat_buses": ghat_buses,
            "routes_under_300km": sum(1 for r in ev_rows if r["dk"] <= 300),
            "routes_under_300km_pct": round(100.0 * sum(1 for r in ev_rows if r["dk"] <= 300) / len(ev_rows), 1),
            "msrtc_routes_under_300km": sum(1 for r, er in zip(routes, ev_rows) if r["o"] == "MSRTC" and er["dk"] <= 300),
            "msrtc_total": sum(1 for r in routes if r["o"] == "MSRTC"),
            "phases": phase_summary,
            "top_swap_hubs": top_swap_hubs,
        },
        "rows": ev_rows,
    }

    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    OUT_PATH.write_text(raw, encoding="utf-8")
    print(f"Wrote {OUT_PATH}: {len(raw)/1024:.1f} KB")
    print(json.dumps(payload["summary"], indent=2))


if __name__ == "__main__":
    main()

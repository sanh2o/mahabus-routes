#!/usr/bin/env python3
"""Build compact static JSON dataset for the MahaBus interactive map & metrics explorer.

Reads:
  - data/routes.jsonl (all 3,884 canonical MahaBus routes)
  - data/inputs/msrtc_bus_gtfs_2026-11-21.zip (1,050 geocoded stops + 2,890 road-snapped shapes)

Writes:
  - web/data/mahabus_web.json (compact, zero-backend static bundle)
"""
from __future__ import annotations

import csv
import io
import json
import math
import re
import zipfile
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ROUTES_PATH = ROOT / "data" / "routes.jsonl"
GTFS_ZIP = ROOT / "data" / "inputs" / "msrtc_bus_gtfs_2026-11-21.zip"
OUT_PATH = ROOT / "web" / "data" / "mahabus_web.json"

# Fallback city coordinates for Zingbus / municipal anchors not directly in stops.txt
EXTRA_PLACES: dict[str, tuple[float, float]] = {
    "mumbai": (19.0760, 72.8777),
    "mumbai central": (18.9690, 72.8194),
    "dadar": (19.0178, 72.8478),
    "borivali": (19.2307, 72.8567),
    "swargate": (18.5018, 73.8636),
    "pune": (18.5204, 73.8567),
    "thane": (19.2183, 72.9781),
    "navi mumbai": (19.0330, 73.0297),
    "mira bhayandar": (19.2952, 72.8544),
    "nashik": (19.9975, 73.7898),
    "nagpur": (21.1458, 79.0882),
    "aurangabad": (19.8762, 75.3433),
    "chhatrapati sambhajinagar": (19.8762, 75.3433),
    "kolhapur": (16.7050, 74.2433),
    "solapur": (17.6599, 75.9064),
    "satara": (17.6805, 74.0183),
    "sangli": (16.8524, 74.5815),
    "shirdi": (19.7645, 74.4762),
    "lonavala": (18.7557, 73.4091),
    "mahabaleshwar": (17.9307, 73.6477),
    "ratnagiri": (16.9902, 73.3120),
    "goa": (15.4909, 73.8278),
    "panaji": (15.4909, 73.8278),
    "mapusa": (15.5937, 73.8142),
    "indore": (22.7196, 75.8577),
    "surat": (21.1702, 72.8311),
    "ahmedabad": (23.0225, 72.5714),
    "vadodara": (22.3072, 73.1812),
    "hyderabad": (17.3850, 78.4867),
    "bangalore": (12.9716, 77.5946),
    "bengaluru": (12.9716, 77.5946),
    "belgaum": (15.8497, 74.4977),
    "belagavi": (15.8497, 74.4977),
    "hubli": (15.3647, 75.1240),
    "ujjain": (23.1765, 75.7885),
    "bhopal": (23.2599, 77.4126),
    "udaipur": (24.5854, 73.7125),
    "amravati": (20.9320, 77.7523),
    "akola": (20.7002, 77.0082),
    "jalgaon": (21.0077, 75.5626),
    "dhule": (20.9042, 74.7749),
    "nanded": (19.1383, 77.3210),
    "latur": (18.4088, 76.5604),
    "chandrapur": (19.9615, 79.2961),
    "wardha": (20.7453, 78.6022),
    "yavatmal": (20.3888, 78.1204),
    "beed": (18.9891, 75.7601),
    "ahmednagar": (19.0948, 74.7480),
    "ahilyanagar": (19.0948, 74.7480),
    "karad": (17.2891, 74.1818),
    "panvel": (18.9894, 73.1175),
    "kalyan": (19.2403, 73.1305),
    "malegaon": (20.5579, 74.5287),
}

# Approximate Maharashtra state boundary polygon (clockwise, deg lat/lon) for clean cartographic framing
MH_OUTLINE: list[list[float]] = [
    [20.13, 72.76], [20.25, 73.10], [20.78, 73.58], [21.35, 73.78], [21.95, 74.02],
    [22.02, 74.45], [21.52, 74.98], [21.38, 75.60], [21.25, 76.25], [21.70, 76.95],
    [21.62, 77.65], [21.45, 78.42], [21.65, 79.15], [21.48, 79.88], [21.20, 80.52],
    [20.55, 80.78], [19.85, 80.60], [19.10, 80.42], [18.70, 80.12], [18.88, 79.55],
    [19.55, 79.05], [19.82, 78.30], [19.55, 77.72], [18.80, 77.82], [18.22, 77.45],
    [17.78, 76.78], [17.45, 76.12], [17.08, 75.70], [16.92, 75.02], [16.45, 74.52],
    [15.88, 74.22], [15.65, 73.68], [16.05, 73.47], [16.65, 73.32], [17.18, 73.25],
    [17.92, 73.02], [18.58, 72.90], [18.92, 72.81], [19.30, 72.78], [19.75, 72.72],
    [20.13, 72.76],
]


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(min(1.0, a)))


def polyline_km(pts: list[tuple[float, float]]) -> float:
    tot = 0.0
    for i in range(1, len(pts)):
        tot += haversine_km(pts[i - 1][0], pts[i - 1][1], pts[i][0], pts[i][1])
    return tot


def dp_simplify(pts: list[tuple[float, float]], eps: float = 0.012) -> list[tuple[float, float]]:
    """Iterative Douglas-Peucker polyline simplification."""
    if len(pts) <= 2:
        return pts
    keep = [False] * len(pts)
    keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        a, b = stack.pop()
        if b - a <= 1:
            continue
        ax, ay = pts[a]
        bx, by = pts[b]
        dx, dy = bx - ax, by - ay
        denom = math.hypot(dx, dy)
        best_i = -1
        best_d = 0.0
        for i in range(a + 1, b):
            px, py = pts[i]
            if denom == 0.0:
                d = math.hypot(px - ax, py - ay)
            else:
                d = abs(dy * px - dx * py + bx * ay - by * ax) / denom
            if d > best_d:
                best_d = d
                best_i = i
        if best_d > eps and best_i != -1:
            keep[best_i] = True
            stack.append((a, best_i))
            stack.append((best_i, b))
    return [p for p, k in zip(pts, keep) if k]


def norm_place(s: str) -> str:
    s = re.sub(r"\([^)]*\)", "", s or "").strip().lower()
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    return s


def parse_hhmm(s: str) -> int | None:
    if not s or ":" not in s:
        return None
    try:
        h, m = s.split(":")[:2]
        return int(h) * 60 + int(m)
    except ValueError:
        return None


def main() -> None:
    # 1. Load GTFS stops, trip->shape mapping, and shapes
    gtfs_stops: dict[str, tuple[str, float, float]] = {}
    stop_name_to_id: dict[str, str] = {}
    route_dir_shape: dict[tuple[str, str, str], str] = {}
    raw_shapes: dict[str, list[tuple[int, float, float]]] = defaultdict(list)

    with zipfile.ZipFile(GTFS_ZIP) as zf:
        for row in csv.DictReader(io.TextIOWrapper(zf.open("stops.txt"), encoding="utf-8-sig")):
            sid = row["stop_id"]
            name = row["stop_name"].strip()
            lat, lon = float(row["stop_lat"]), float(row["stop_lon"])
            gtfs_stops[sid] = (name, lat, lon)
            stop_name_to_id.setdefault(norm_place(name), sid)

        trip_info: dict[str, tuple[str, str]] = {}
        for row in csv.DictReader(io.TextIOWrapper(zf.open("trips.txt"), encoding="utf-8-sig")):
            trip_info[row["trip_id"]] = (row["route_id"], row.get("shape_id", ""))

        trip_ends: dict[str, list[tuple[int, str]]] = defaultdict(list)
        for row in csv.DictReader(io.TextIOWrapper(zf.open("stop_times.txt"), encoding="utf-8-sig")):
            tid = row["trip_id"]
            if tid in trip_info:
                trip_ends[tid].append((int(row["stop_sequence"]), row["stop_id"]))

        for tid, seqs in trip_ends.items():
            if len(seqs) < 2:
                continue
            seqs.sort()
            rid, shid = trip_info[tid]
            if shid:
                route_dir_shape.setdefault((rid, seqs[0][1], seqs[-1][1]), shid)

        needed_shapes = set(route_dir_shape.values())
        for row in csv.DictReader(io.TextIOWrapper(zf.open("shapes.txt"), encoding="utf-8-sig")):
            shid = row["shape_id"]
            if shid in needed_shapes:
                raw_shapes[shid].append((
                    int(row["shape_pt_sequence"]),
                    float(row["shape_pt_lat"]),
                    float(row["shape_pt_lon"]),
                ))

    # Simplify shapes & precompute exact highway distances
    shape_index_by_id: dict[str, int] = {}
    shapes_out: list[list[float]] = []
    shape_km_by_id: dict[str, float] = {}
    for shid, pts_seq in raw_shapes.items():
        pts_seq.sort(key=lambda x: x[0])
        pts = [(lat, lon) for _, lat, lon in pts_seq]
        shape_km_by_id[shid] = round(polyline_km(pts), 1)
        simp = dp_simplify(pts, eps=0.012)
        flat: list[float] = []
        for lat, lon in simp:
            flat.append(round(lat, 3))
            flat.append(round(lon, 3))
        shape_index_by_id[shid] = len(shapes_out)
        shapes_out.append(flat)

    # 2. Build unified stops table
    stops_list: list[dict] = []
    stop_idx_by_key: dict[str, int] = {}

    def ensure_stop(key: str, name: str, lat: float, lon: float) -> int:
        if key in stop_idx_by_key:
            return stop_idx_by_key[key]
        idx = len(stops_list)
        stop_idx_by_key[key] = idx
        stops_list.append({
            "id": key,
            "name": name,
            "lat": round(lat, 4),
            "lon": round(lon, 4),
            "out_r": 0,
            "in_r": 0,
            "trips": 0,
            "hours": [0] * 24,
            "ops": set(),
        })
        return idx

    for sid, (name, lat, lon) in sorted(gtfs_stops.items()):
        ensure_stop(sid, name, lat, lon)

    def resolve_place_stop(place: str, operator_code: str = "") -> int | None:
        np = norm_place(place)
        if np in stop_name_to_id:
            return stop_idx_by_key[stop_name_to_id[np]]
        # Try first word or known extra place
        if np in EXTRA_PLACES:
            lat, lon = EXTRA_PLACES[np]
            return ensure_stop(f"ext_{np.replace(' ', '_')}", place.strip(), lat, lon)
        for k, (lat, lon) in EXTRA_PLACES.items():
            if np.startswith(k + " ") or np.endswith(" " + k):
                return ensure_stop(f"ext_{k.replace(' ', '_')}", k.title(), lat, lon)
        # Operator city hub fallback for municipal routes
        op_hub = {
            "BEST": ("mumbai", "Mumbai (BEST)", 19.0760, 72.8777),
            "TMT": ("thane", "Thane (TMT)", 19.2183, 72.9781),
            "PMPML": ("pune", "Pune (PMPML)", 18.5204, 73.8567),
            "MBMT": ("mira_bhayandar", "Mira-Bhayandar (MBMT)", 19.2952, 72.8544),
            "CHALO": ("mumbai", "Mumbai (Chalo)", 19.0760, 72.8777),
        }.get(operator_code)
        if op_hub:
            return ensure_stop(f"hub_{op_hub[0]}", op_hub[1], op_hub[2], op_hub[3])
        return None

    # 3. Process all routes from routes.jsonl
    raw_routes = [json.loads(ln) for ln in ROUTES_PATH.read_text().splitlines() if ln.strip()]
    routes_out: list[dict] = []
    hourly_departures = [0] * 24
    op_stats: dict[str, dict] = defaultdict(lambda: {
        "routes": 0, "scheduled": 0, "trips": 0, "mapped": 0, "kind": "govt"
    })

    for rec in raw_routes:
        op = rec["operator"]["code"]
        kind = rec["operator"]["type"]
        rt = rec["route"]
        sch = rec.get("schedule") or {}
        extra = rec.get("extra") or {}

        from_name = (rt.get("from") or "").strip()
        to_name = (rt.get("to") or "").strip()
        ref = (rt.get("ref") or "").strip()
        via = rt.get("via") or []

        # Departures in minutes since midnight
        dep_mins: list[int] = []
        for ds in (sch.get("departures") or []):
            m = parse_hhmm(ds)
            if m is not None:
                dep_mins.append(m)
        if not dep_mins:
            f_m = parse_hhmm(sch.get("first_departure") or "")
            l_m = parse_hhmm(sch.get("last_departure") or "")
            bpd = int(sch.get("buses_per_day") or 0)
            if f_m is not None and l_m is not None and bpd > 1:
                span = l_m - f_m if l_m >= f_m else (l_m + 1440 - f_m)
                step = span / max(1, bpd - 1)
                dep_mins = [int(round((f_m + i * step))) % 1440 for i in range(bpd)]
            elif f_m is not None:
                dep_mins = [f_m]
        dep_mins = sorted(set(dep_mins))

        trips_n = int(sch.get("buses_per_day") or len(dep_mins) or 0)
        dur = sch.get("duration_minutes")
        dist = sch.get("distance_km")

        # Stop indices & road shape
        fi: int | None = None
        ti: int | None = None
        sh_idx: int | None = None

        f_sid = extra.get("from_stop_id")
        t_sid = extra.get("to_stop_id")
        gtfs_rid = extra.get("gtfs_route_id")

        if f_sid in stop_idx_by_key and t_sid in stop_idx_by_key:
            fi = stop_idx_by_key[f_sid]
            ti = stop_idx_by_key[t_sid]
            shid = route_dir_shape.get((gtfs_rid, f_sid, t_sid))
            if shid and shid in shape_index_by_id:
                sh_idx = shape_index_by_id[shid]
                if not dist:
                    dist = shape_km_by_id[shid]
        else:
            fi = resolve_place_stop(from_name, op)
            ti = resolve_place_stop(to_name, op)
            if fi is not None and ti is not None and fi != ti:
                # Build polyline through geocoded via stops for intercity routes (e.g. Zingbus)
                poly_pts = [(stops_list[fi]["lat"], stops_list[fi]["lon"])]
                for vp in via:
                    vi = resolve_place_stop(vp, "")
                    if vi is not None:
                        p = (stops_list[vi]["lat"], stops_list[vi]["lon"])
                        if p != poly_pts[-1]:
                            poly_pts.append(p)
                end_p = (stops_list[ti]["lat"], stops_list[ti]["lon"])
                if end_p != poly_pts[-1]:
                    poly_pts.append(end_p)
                flat = []
                for lat, lon in poly_pts:
                    flat.append(round(lat, 3))
                    flat.append(round(lon, 3))
                sh_idx = len(shapes_out)
                shapes_out.append(flat)
                if not dist:
                    dist = round(polyline_km(poly_pts) * 1.18, 1)

        # Compute headway & speed metrics
        headway = None
        if len(dep_mins) >= 2:
            gaps = [dep_mins[i] - dep_mins[i - 1] for i in range(1, len(dep_mins)) if dep_mins[i] > dep_mins[i - 1]]
            if gaps:
                headway = round(sum(gaps) / len(gaps))
        speed_kmh = round(dist / (dur / 60.0), 1) if (dist and dur and dur > 0) else None

        # Accumulate global & stop stats
        os_rec = op_stats[op]
        os_rec["routes"] += 1
        os_rec["kind"] = kind
        if dep_mins or trips_n > 0:
            os_rec["scheduled"] += 1
            os_rec["trips"] += trips_n
        if sh_idx is not None:
            os_rec["mapped"] += 1

        for m in dep_mins:
            hr = (m // 60) % 24
            hourly_departures[hr] += 1

        if fi is not None:
            st = stops_list[fi]
            st["out_r"] += 1
            st["trips"] += trips_n
            st["ops"].add(op)
            for m in dep_mins:
                st["hours"][(m // 60) % 24] += 1
        if ti is not None and ti != fi:
            st = stops_list[ti]
            st["in_r"] += 1
            st["ops"].add(op)

        routes_out.append({
            "u": rec["uid"],
            "o": op,
            "k": "g" if kind == "govt" else "p",
            "r": ref,
            "f": from_name,
            "t": to_name,
            "v": via[:8],
            "fi": fi,
            "ti": ti,
            "n": trips_n,
            "d": dep_mins,
            "dur": dur,
            "km": round(float(dist), 1) if dist else None,
            "spd": speed_kmh,
            "hw": headway,
            "fm": sch.get("fare_min"),
            "fx": sch.get("fare_max"),
            "sh": sh_idx,
            "src": rec["source"]["key"],
        })

    # Compact stops array: [id, name, lat, lon, out_routes, in_routes, daily_departures, peak_hour, ops_str]
    stops_compact = []
    for st in stops_list:
        hrs = st["hours"]
        peak_hr = hrs.index(max(hrs)) if max(hrs) > 0 else -1
        stops_compact.append([
            st["id"],
            st["name"],
            st["lat"],
            st["lon"],
            st["out_r"],
            st["in_r"],
            st["trips"],
            peak_hr,
            ",".join(sorted(st["ops"])),
        ])

    # Top hubs summary
    total_trips = sum(r["n"] for r in routes_out)
    mapped_routes = sum(1 for r in routes_out if r["sh"] is not None)
    scheduled_routes = sum(1 for r in routes_out if r["n"] > 0)
    durs = [r["dur"] for r in routes_out if r["dur"]]
    kms = [r["km"] for r in routes_out if r["km"]]

    payload = {
        "meta": {
            "built_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "total_routes": len(routes_out),
            "mapped_routes": mapped_routes,
            "scheduled_routes": scheduled_routes,
            "total_daily_trips": total_trips,
            "total_stops": len(stops_compact),
            "total_shapes": len(shapes_out),
            "median_duration_min": int(sorted(durs)[len(durs) // 2]) if durs else 0,
            "median_distance_km": round(sorted(kms)[len(kms) // 2], 1) if kms else 0,
            "hourly_departures": hourly_departures,
            "operators": dict(sorted(op_stats.items(), key=lambda kv: -kv[1]["routes"])),
            "attribution": "MSRTC timetables via reclaimchennai/India_GTFS (Nov 2026 OCR of MSRTC divisional PDFs); municipal routes via OpenStreetMap (ODbL 1.0); intercity private routes via Zingbus.",
        },
        "outline": MH_OUTLINE,
        "stops": stops_compact,
        "shapes": shapes_out,
        "routes": routes_out,
    }

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    raw_json = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    OUT_PATH.write_text(raw_json, encoding="utf-8")
    print(f"Wrote {OUT_PATH}: {len(raw_json)/1024/1024:.2f} MB")
    print("Meta:", json.dumps(payload["meta"], indent=2))


if __name__ == "__main__":
    main()

"""Unit tests for MahaBus.

Run with::

    python3 -m unittest discover -s tests -v
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mahapbus import gazetteer, htmlutil, identity, parsing
from mahapbus.models import RouteRecord, Schedule
from mahapbus.sources.base import Candidate
from mahapbus.sources.osm import OsmSource
from mahapbus.sources.tables import parse_timetable_table
from mahapbus.sources.zingbus import ZingbusSource
from mahapbus.store import RouteStore


class TestIdentity(unittest.TestCase):
    def test_normalize_place_drops_structural_suffixes(self):
        self.assertEqual(identity.normalize_place("Balewadi Depot"), "balewadi")
        self.assertEqual(identity.normalize_place("Pune Bus Stand"), "pune")
        # a bare "station" is meaningful and must survive
        self.assertEqual(identity.normalize_place("Pune Station"), "pune station")

    def test_operator_aliases(self):
        cases = {
            "The Brihanmumbai Electric Supply & Transport Undertaking": "BEST",
            "BEST Undertaking": "BEST",
            "Thane Muncipal Transport": "TMT",     # OSM typo
            "Pune Mahanagar Parivahan Mahamandal Ltd": "PMPML",
            "MSRTC": "MSRTC",
            "ST": "MSRTC",
            "zingbus": "ZINGBUS",
        }
        for raw, expected in cases.items():
            code, known = identity.canonical_operator(raw)
            self.assertEqual(code, expected, raw)
            self.assertTrue(known, raw)

    def test_unknown_operator_is_stable_slug(self):
        code, known = identity.canonical_operator("Sai Travels")
        self.assertEqual(code, "SAI-TRAVELS")
        self.assertFalse(known)

    def test_ref_from_name(self):
        self.assertEqual(
            identity.derive_ref_from_name("Bus 256: Balewadi Depot => Pune Station"),
            "256",
        )
        self.assertEqual(identity.derive_ref_from_name("AS 13"), "AS 13")
        self.assertEqual(identity.normalize_ref("0256"), "256")

    def test_uid_is_deterministic_and_directional(self):
        a = identity.route_uid("PMPML", "81", "Pune Station", "Kumbare Park")
        b = identity.route_uid("PMPML", "81", "Pune Station", "Kumbare Park")
        c = identity.route_uid("PMPML", "81", "Kumbare Park", "Pune Station")
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)
        self.assertTrue(a.startswith("mhbus:"))

    def test_uid_ignores_cosmetic_differences(self):
        a = identity.route_uid("BEST", "A 13", "Sion Depot", "CST")
        b = identity.route_uid("BEST", "a13", "Sion", "CST")
        self.assertEqual(a, b)


class TestParsing(unittest.TestCase):
    def test_times(self):
        self.assertEqual(parsing.parse_time_24h("9:45 PM"), "21:45")
        self.assertEqual(parsing.parse_time_24h("4:50 PM"), "16:50")
        self.assertEqual(parsing.parse_time_24h("12:05 AM"), "00:05")
        self.assertEqual(parsing.parse_time_24h("21:30"), "21:30")
        self.assertIsNone(parsing.parse_time_24h("not a time"))

    def test_durations(self):
        self.assertEqual(parsing.parse_duration_minutes("2h 50m"), 170)
        self.assertEqual(parsing.parse_duration_minutes("12h"), 720)
        self.assertEqual(parsing.parse_duration_minutes("45m"), 45)
        self.assertIsNone(parsing.parse_duration_minutes("soon"))

    def test_money_and_distance(self):
        self.assertEqual(parsing.parse_money("₹ 1,207"), 1207.0)
        self.assertEqual(parsing.parse_km("132 km"), 132.0)


class TestGazetteer(unittest.TestCase):
    def test_membership(self):
        self.assertTrue(gazetteer.in_maharashtra("Pune"))
        self.assertTrue(gazetteer.in_maharashtra("Bombay"))
        self.assertFalse(gazetteer.in_maharashtra("Goa"))
        self.assertIsNone(gazetteer.in_maharashtra("Somewhereville"))

    def test_scope_basis(self):
        self.assertEqual(
            gazetteer.scope_with_basis("Mumbai", "Goa", "ZINGBUS"),
            ("maharashtra", "endpoint_gazetteer"),
        )
        self.assertEqual(
            gazetteer.scope_with_basis("Hyderabad", "Bangalore", "ZINGBUS"),
            ("outside", "known_out_of_state"),
        )
        cls, basis = gazetteer.scope_with_basis("Stop Alpha", "Stop Beta", "BEST")
        self.assertEqual(cls, "maharashtra")
        self.assertEqual(basis, "operator_jurisdiction:Mumbai")
        self.assertEqual(
            gazetteer.scope_with_basis("Xyz", "Abc", "UNKNOWN"),
            ("unverified", "unknown"),
        )


class TestStore(unittest.TestCase):
    def _store(self):
        tmp = Path(tempfile.mkdtemp())
        return RouteStore(tmp / "routes.jsonl", tmp / "seen.json")

    def _record(self, ref="81", frm="Pune Station", to="Kumbare Park"):
        return RouteRecord.build(
            operator_name="PMPML", from_place=frm, to_place=to,
            source_key="test", source_kind="govt",
            source_url="https://example.test/1",
            source_license="test", source_attribution="test",
            route_ref=ref,
        )

    def test_add_is_idempotent(self):
        store = self._store()
        added, dupes = store.add([self._record()])
        self.assertEqual((added, dupes), (1, 0))
        added, dupes = store.add([self._record()])
        self.assertEqual((added, dupes), (0, 1))
        self.assertEqual(len(store), 1)

    def test_duplicates_within_one_batch_collapse(self):
        store = self._store()
        added, dupes = store.add([self._record(), self._record()])
        self.assertEqual((added, dupes), (1, 1))

    def test_records_survive_reload(self):
        store = self._store()
        store.add([self._record()])
        reloaded = RouteStore(store.routes_path, store.seen_file.path)
        self.assertEqual(len(list(reloaded.iter_records())), 1)
        self.assertEqual(len(reloaded), 1)

    def test_verify_flags_out_of_state(self):
        store = self._store()
        record = RouteRecord.build(
            operator_name="ZINGBUS", from_place="Hyderabad", to_place="Bangalore",
            source_key="test", source_kind="private",
            source_url="https://example.test/2",
            source_license="test", source_attribution="test",
        )
        store.add([record])
        report = store.verify()
        self.assertFalse(report["ok"])
        self.assertEqual(report["outside_maharashtra"], 1)


class TestHtmlUtil(unittest.TestCase):
    HTML = (
        '<div class="programmaticTable_tableRow__abc">'
        '<div class="programmaticTable_tableRowName__x">Avg. Bus Duration</div>'
        '<div class="programmaticTable_separator__y">:</div>'
        '<div class="programmaticTable_tableRowValue__z">2h 50m</div>'
        "</div>"
        '<span class="routeCityDistanceName">Mumbai</span>'
        '<span class="routeCityDistanceName active">Pune</span>'
    )

    def test_parse_returns_root(self):
        root = htmlutil.parse(self.HTML)
        self.assertIsNotNone(root)
        self.assertIn("Avg. Bus Duration", root.text)

    def test_class_prefix_matching(self):
        root = htmlutil.parse(self.HTML)
        rows = root.find_all(class_prefix="programmaticTable_tableRow__")
        self.assertEqual(len(rows), 1)


class TestSourceParsers(unittest.TestCase):
    OSM_PAYLOAD = json.dumps({
        "elements": [
            {"type": "relation", "id": 1, "tags": {
                "route": "bus", "ref": "256",
                "name": "Bus 256: Balewadi Depot => Pune Station",
                "operator": "PMPML", "from": "Balewadi Depot",
                "to": "Pune Station", "network": "PMPML"}},
            {"type": "relation", "id": 2, "tags": {
                "route": "bus", "ref": "A 13",
                "operator": "The Brihanmumbai Electric Supply & Transport Undertaking",
                "name": "AS 13: Sion => CST", "from": "Sion", "to": "CST"}},
            # no operator -> must be skipped
            {"type": "relation", "id": 3,
             "tags": {"route": "bus", "from": "A", "to": "B"}},
        ]
    })

    def test_osm_parse(self):
        cand = Candidate(url="file:///tmp/x.json", meta={"endpoint": "test"})
        records = list(OsmSource().parse(cand, self.OSM_PAYLOAD))
        self.assertEqual(len(records), 2)
        self.assertEqual(records[0].operator_code, "PMPML")
        self.assertEqual(records[0].route_ref, "256")
        self.assertEqual(records[1].operator_code, "BEST")
        self.assertEqual(records[1].route_ref, "A 13")
        self.assertEqual(records[0].source_kind, "govt")
        self.assertEqual(records[0].scope, "maharashtra")

    ZB_PAGE = """
    <html><head><title>Mumbai to Pune Bus Ticket Booking</title></head><body>
    <div class="programmaticTable_tableRow__a">
      <div class="programmaticTable_tableRowName__b">Earliest Bus</div>
      <div class="programmaticTable_tableRowValue__c">4:50 PM</div></div>
    <div class="programmaticTable_tableRow__a">
      <div class="programmaticTable_tableRowName__b">Last Bus</div>
      <div class="programmaticTable_tableRowValue__c">9:45 PM</div></div>
    <div class="programmaticTable_tableRow__a">
      <div class="programmaticTable_tableRowName__b">Avg. Bus Duration</div>
      <div class="programmaticTable_tableRowValue__c">2h 50m</div></div>
    <div class="programmaticTable_tableRow__a">
      <div class="programmaticTable_tableRowName__b">Distance</div>
      <div class="programmaticTable_tableRowValue__c">132 km</div></div>
    <div class="programmaticTable_tableRow__a">
      <div class="programmaticTable_tableRowName__b">Cheapest Bus Ticket</div>
      <div class="programmaticTable_tableRowValue__c">₹ 304</div></div>
    <div class="programmaticTable_tableRow__a">
      <div class="programmaticTable_tableRowName__b">No of Daily Buses</div>
      <div class="programmaticTable_tableRowValue__c">5</div></div>
    <div class="programmaticTable_tableRow__a">
      <div class="programmaticTable_tableRowName__b">Bus Type</div>
      <div class="programmaticTable_tableRowValue__c">Volvo Eicher A/C Sleeper</div></div>
    <span class="routeCityDistanceName">Mumbai</span>
    <span class="routeCityDistanceName">Lonavala</span>
    <span class="routeCityDistanceName">Pune</span>
    </body></html>
    """

    def test_zingbus_parse(self):
        cand = Candidate(
            url="https://www.zingbus.com/bus-tickets/mumbai-to-pune-bus-route",
            meta={"stage": "route", "from_slug": "mumbai", "to_slug": "pune",
                  "seed_in_mh": True},
        )
        records = list(ZingbusSource().parse(cand, self.ZB_PAGE))
        self.assertEqual(len(records), 1)
        record = records[0]
        self.assertEqual(record.operator_code, "ZINGBUS")
        self.assertEqual((record.from_place, record.to_place), ("Mumbai", "Pune"))
        self.assertEqual(record.via, ["Lonavala"])
        self.assertEqual(record.schedule.first_departure, "16:50")
        self.assertEqual(record.schedule.last_departure, "21:45")
        self.assertEqual(record.schedule.duration_minutes, 170)
        self.assertEqual(record.schedule.distance_km, 132.0)
        self.assertEqual(record.schedule.fare_min, 304.0)
        self.assertEqual(record.schedule.buses_per_day, 5)
        self.assertEqual(record.schedule.bus_types,
                         ["Volvo Eicher A/C Sleeper"])
        self.assertEqual(record.source_kind, "private")
        self.assertEqual(record.scope, "maharashtra")

    TABLE_HTML = """
    <table>
      <tr><th>Sr No</th><th>From</th><th>To</th><th>Route No</th>
          <th>Dep</th><th>Fare</th></tr>
      <tr><td>1</td><td>Pune</td><td>Nashik</td><td>1101</td>
          <td>06:15</td><td>Rs 380</td></tr>
      <tr><td>2</td><td>Pune</td><td>Kolhapur</td><td>1204</td>
          <td>07:00</td><td>Rs 420</td></tr>
    </table>
    """

    def test_generic_table_parser(self):
        records = parse_timetable_table(
            self.TABLE_HTML, source_key="msrtc", source_kind="govt",
            source_url="https://example.test/tt", source_license="govt",
            source_attribution="MSRTC", default_operator="MSRTC",
        )
        self.assertEqual(len(records), 2)
        first = records[0]
        self.assertEqual((first.from_place, first.to_place), ("Pune", "Nashik"))
        self.assertEqual(first.route_ref, "1101")
        self.assertEqual(first.schedule.first_departure, "06:15")
        self.assertEqual(first.schedule.fare_min, 380.0)
        self.assertEqual(first.operator_code, "MSRTC")

    def test_table_parser_returns_nothing_when_unrecognisable(self):
        records = parse_timetable_table(
            "<table><tr><td>hello</td><td>world</td></tr></table>",
            source_key="msrtc", source_kind="govt",
            source_url="https://example.test/x", source_license="govt",
            source_attribution="MSRTC", default_operator="MSRTC",
        )
        self.assertEqual(records, [])


class GtfsTests(unittest.TestCase):
    def test_parse_gtfs_zip_directional_and_overnight(self):
        import zipfile
        from mahapbus.sources.gtfs import parse_gtfs_zip

        with tempfile.TemporaryDirectory() as tmp:
            zpath = Path(tmp) / "msrtc.zip"
            with zipfile.ZipFile(zpath, "w") as zf:
                zf.writestr(
                    "agency.txt",
                    "agency_id,agency_name,agency_url,agency_timezone\n"
                    "MSRTC,Maharashtra State Road Transport Corporation,https://msrtc.maharashtra.gov.in/,Asia/Kolkata\n",
                )
                zf.writestr(
                    "stops.txt",
                    "stop_id,stop_name,stop_lat,stop_lon\n"
                    "pune,Pune,18.52,73.85\n"
                    "nashik,Nashik,19.99,73.79\n"
                    "sangamner,Sangamner,19.57,74.21\n",
                )
                zf.writestr(
                    "routes.txt",
                    "route_id,agency_id,route_short_name,route_long_name,route_type\n"
                    "r1,MSRTC,PNQ-NSK,Pune – Nashik,3\n",
                )
                zf.writestr(
                    "trips.txt",
                    "route_id,service_id,trip_id,direction_id\n"
                    "r1,daily,t1,0\n"
                    "r1,daily,t2,0\n"
                    "r1,daily,t3,1\n",
                )
                zf.writestr(
                    "stop_times.txt",
                    "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n"
                    "t1,06:00:00,06:00:00,pune,1\n"
                    "t1,09:00:00,09:00:00,sangamner,2\n"
                    "t1,11:30:00,11:30:00,nashik,3\n"
                    "t2,22:30:00,22:30:00,pune,1\n"
                    "t2,28:00:00,28:00:00,nashik,2\n"
                    "t3,07:15:00,07:15:00,nashik,1\n"
                    "t3,12:45:00,12:45:00,pune,2\n",
                )
            recs = parse_gtfs_zip(zpath)
            self.assertEqual(len(recs), 2)
            by_dir = {(r.from_place, r.to_place): r for r in recs}
            fwd = by_dir[("Pune", "Nashik")]
            self.assertEqual(fwd.operator_code, "MSRTC")
            self.assertEqual(fwd.route_ref, "PNQ-NSK")
            self.assertEqual(fwd.schedule.first_departure, "06:00")
            self.assertEqual(fwd.schedule.last_departure, "22:30")
            self.assertEqual(fwd.schedule.buses_per_day, 2)
            self.assertEqual(fwd.schedule.duration_minutes, 330)
            self.assertEqual(fwd.via, ["Sangamner"])
            self.assertEqual(fwd.extra["from_coords"], [18.52, 73.85])
            rev = by_dir[("Nashik", "Pune")]
            self.assertEqual(rev.schedule.buses_per_day, 1)
            self.assertNotEqual(fwd.uid, rev.uid)


if __name__ == "__main__":
    unittest.main()


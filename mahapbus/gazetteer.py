"""A small gazetteer used to enforce the Maharashtra scope rule.

``in_maharashtra()`` answers three-valued: ``True`` (known Maharashtra place),
``False`` (known non-Maharashtra place) or ``None`` (not in the list). That
distinction matters: a record with two unknown endpoints is *unverified*, not
*outside*, and the scraper reports it as such instead of silently dropping it.

The list is hand-curated for bus-relevant places: the 36 districts, the big bus
hubs, and the towns that turn up as endpoints in Maharashtra bus data (Konkan
and Vidarbha included).
"""

from __future__ import annotations

from .identity import normalize_place, normalize_text

MAHARASHTRA_DISTRICTS = (
    "Ahmednagar", "Akola", "Amravati", "Beed", "Bhandara", "Buldhana",
    "Chandrapur", "Dhule", "Gadchiroli", "Gondia", "Hingoli", "Jalgaon",
    "Jalna", "Kolhapur", "Latur", "Mumbai City", "Mumbai Suburban", "Nagpur",
    "Nanded", "Nandurbar", "Nashik", "Osmanabad", "Palghar", "Parbhani",
    "Pune", "Raigad", "Ratnagiri", "Sangli", "Satara", "Sindhudurg",
    "Solapur", "Thane", "Wardha", "Washim", "Yavatmal",
    "Chhatrapati Sambhajinagar",
)

#: alias (normalised) -> canonical display name
MAHARASHTRA_PLACES: dict[str, str] = {
    # Mumbai Metropolitan Region
    "mumbai": "Mumbai", "bombay": "Mumbai", "mumbai city": "Mumbai",
    "greater mumbai": "Mumbai", "mumbai cst": "Mumbai", "csmt": "Mumbai",
    "dadar": "Mumbai", "andheri": "Mumbai", "borivali": "Mumbai",
    "bandra": "Mumbai", "kurla": "Mumbai", "chembur": "Mumbai",
    "vashi": "Navi Mumbai", "navi mumbai": "Navi Mumbai", "panvel": "Panvel",
    "nerul": "Navi Mumbai", "belapur": "Navi Mumbai", "airoli": "Navi Mumbai",
    "thane": "Thane", "kalyan": "Kalyan", "dombivli": "Dombivli",
    "ulhasnagar": "Ulhasnagar", "ambernath": "Ambernath", "badlapur": "Badlapur",
    "bhiwandi": "Bhiwandi", "mira bhayander": "Mira-Bhayander",
    "mira road": "Mira-Bhayander", "bhayander": "Mira-Bhayander",
    "vasai": "Vasai", "virar": "Virar", "nalasopara": "Nalasopara",
    "palghar": "Palghar", "boisar": "Boisar", "dahanu": "Dahanu",
    "murbad": "Murbad", "shahapur": "Shahapur",
    # Pune region
    "pune": "Pune", "poona": "Pune", "pune station": "Pune",
    "pimpri": "Pimpri-Chinchwad", "chinchwad": "Pimpri-Chinchwad",
    "pimpri chinchwad": "Pimpri-Chinchwad", "pcmc": "Pimpri-Chinchwad",
    "balewadi": "Pune", "hinjewadi": "Pune", "swargate": "Pune",
    "katraj": "Pune", "wakad": "Pimpri-Chinchwad", "kothrud": "Pune",
    "lonavala": "Lonavala", "lonavla": "Lonavala", "talegaon": "Talegaon",
    "baramati": "Baramati", "saswad": "Saswad", "phaltan": "Phaltan",
    "shirur": "Shirur", "indapur": "Indapur", "bhor": "Bhor",
    "junnar": "Junnar", "narayangaon": "Narayangaon",
    "rajgurunagar": "Rajgurunagar",
    # Nashik region
    "nashik": "Nashik", "nasik": "Nashik", "nashik road": "Nashik",
    "malegaon": "Malegaon", "manmad": "Manmad", "sinnar": "Sinnar",
    "igatpuri": "Igatpuri", "deolali": "Deolali", "ozar": "Ozar",
    "yeola": "Yeola", "niphad": "Niphad", "dindori": "Dindori",
    "sangamner": "Sangamner", "shirdi": "Shirdi", "kopargaon": "Kopargaon",
    "shrirampur": "Shrirampur", "rahata": "Rahata",
    # Marathwada
    "aurangabad": "Chhatrapati Sambhajinagar",
    "chhatrapati sambhajinagar": "Chhatrapati Sambhajinagar",
    "sambhajinagar": "Chhatrapati Sambhajinagar",
    "jalna": "Jalna", "beed": "Beed", "bid": "Beed",
    "parbhani": "Parbhani", "hingoli": "Hingoli",
    "nanded": "Nanded", "degulur": "Deglur", "deglur": "Deglur",
    "latur": "Latur", "osmanabad": "Dharashiv", "dharashiv": "Dharashiv",
    "udgir": "Udgir", "kallam": "Kallam", "ambajogai": "Ambajogai",
    "majalgaon": "Majalgaon", "gangakhed": "Gangakhed", "selu": "Selu",
}


# --- Vidarbha ---------------------------------------------------------
MAHARASHTRA_PLACES.update({
    "nagpur": "Nagpur", "wardha": "Wardha", "amravati": "Amravati",
    "akola": "Akola", "yavatmal": "Yavatmal", "washim": "Washim",
    "buldhana": "Buldhana", "khamgaon": "Khamgaon", "shegaon": "Shegaon",
    "chandrapur": "Chandrapur", "ballarpur": "Ballarpur",
    "bhandara": "Bhandara", "gondia": "Gondia", "gadchiroli": "Gadchiroli",
    "kamptee": "Kamptee", "kamthi": "Kamptee", "arvi": "Arvi",
    "pulgaon": "Pulgaon", "daryapur": "Daryapur", "achalpur": "Achalpur",
    "morshi": "Morshi", "bramhapuri": "Brahmapuri", "tumsar": "Tumsar",
    "wani": "Wani", "pusad": "Pusad", "digras": "Digras", "darwha": "Darwha",
    # --- Khandesh ---
    "jalgaon": "Jalgaon", "bhusawal": "Bhusawal", "bhusaval": "Bhusawal",
    "dhule": "Dhule", "dhulia": "Dhule", "nandurbar": "Nandurbar",
    "shahada": "Shahada", "amalner": "Amalner", "chalisgaon": "Chalisgaon",
    "pachora": "Pachora", "jamner": "Jamner", "shirpur": "Shirpur",
    "taloda": "Taloda", "dondaicha": "Dondaicha",
    # --- Western Maharashtra ---
    "kolhapur": "Kolhapur", "ichalkaranji": "Ichalkaranji",
    "jayasingpur": "Jaysingpur", "jaysingpur": "Jaysingpur",
    "hatkanangale": "Hatkanangale", "shirala": "Shirala", "kagal": "Kagal",
    "sangli": "Sangli", "miraj": "Miraj", "tazgaon": "Tasgaon",
    "tasgaon": "Tasgaon", "vita": "Vita", "khanapur": "Khanapur",
    "satara": "Satara", "karad": "Karad", "wai": "Wai",
    "mahabaleshwar": "Mahabaleshwar", "panchgani": "Panchgani",
    "solapur": "Solapur", "sholapur": "Solapur", "barshi": "Barshi",
    "pandharpur": "Pandharpur", "mangalvedha": "Mangalvedha",
    "karmala": "Karmala", "akalkot": "Akkalkot", "akkalkot": "Akkalkot",
    "mohol": "Mohol", "kurduvadi": "Kurduvadi", "madha": "Madha",
    # --- Konkan ---
    "ratnagiri": "Ratnagiri", "chiplun": "Chiplun", "dapoli": "Dapoli",
    "guhagar": "Guhagar", "lanja": "Lanja", "rajapur": "Rajapur",
    "gadhinglaj": "Gadhinglaj", "alibaug": "Alibaug", "alibag": "Alibaug",
    "murud": "Murud", "mahad": "Mahad", "roha": "Roha", "pen": "Pen",
    "uran": "Uran", "karjat": "Karjat", "khalapur": "Khalapur",
    "sawantwadi": "Sawantwadi", "kudal": "Kudal", "kankavli": "Kankavli",
    "kankavali": "Kankavli", "vaibhavwadi": "Vaibhavwadi", "malvan": "Malvan",
    "vengurla": "Vengurla", "devgad": "Devgad", "dodamarg": "Dodamarg",
    "oros": "Oros", "banda": "Banda (Sindhudurg)", "kasal": "Kasal",
    # --- Ahmednagar district extras ---
    "ahmednagar": "Ahmednagar", "ahmadnagar": "Ahmednagar",
    "nagar": "Ahmednagar", "shrigonda": "Shrigonda", "khed": "Khed",
    "bhokar": "Bhokar", "mukhed": "Mukhed", "biloli": "Biloli",
})

#: Places that are definitely *not* in Maharashtra; used to prove a route is
#: out of scope instead of guessing.
NON_MAHARASHTRA_PLACES = {
    "goa": "GA", "panaji": "GA", "panjim": "GA", "madgaon": "GA",
    "mapusa": "GA", "calangute": "GA", "vasco": "GA", "margao": "GA",
    "hyderabad": "TS", "secunderabad": "TS", "nizamabad": "TS",
    "bangalore": "KA", "bengaluru": "KA", "mysore": "KA", "mysuru": "KA",
    "belgaum": "KA", "belagavi": "KA", "hubli": "KA", "hubballi": "KA",
    "dharwad": "KA", "gulbarga": "KA", "kalaburagi": "KA", "bijapur": "KA",
    "vijayapura": "KA", "mangalore": "KA", "mangaluru": "KA",
    "surat": "GJ", "ahmedabad": "GJ", "vadodara": "GJ", "baroda": "GJ",
    "rajkot": "GJ", "navsari": "GJ", "vapi": "GJ", "valsad": "GJ",
    "bharuch": "GJ", "ankleshwar": "GJ", "dwarka": "GJ", "gandhidham": "GJ",
    "bhavnagar": "GJ", "junagadh": "GJ", "mundra": "GJ", "jetpur": "GJ",
    "indore": "MP", "bhopal": "MP", "ujjain": "MP", "khandwa": "MP",
    "burhanpur": "MP", "khargone": "MP", "sendhwa": "MP", "jhabua": "MP",
    "daman": "DD", "silvassa": "DN", "diu": "DD",
    "delhi": "DL", "jaipur": "RJ", "udaipur": "RJ", "ajmer": "RJ",
    "agra": "UP", "kanpur": "UP", "lucknow": "UP", "gorakhpur": "UP",
    "varanasi": "UP", "tirupati": "AP", "tirupathi": "AP", "vijayawada": "AP",
    "visakhapatnam": "AP", "warangal": "TS", "karimnagar": "TS",
    "chennai": "TN", "coimbatore": "TN", "ernakulam": "KL", "kochi": "KL",
    "kolkata": "WB", "bhubaneswar": "OD", "chandigarh": "CH",
    "amritsar": "PB", "jalandhar": "PB", "jammu": "JK", "dehradun": "UK",
    "haridwar": "UK", "shimla": "HP", "dharamshala": "HP",
}


#: Jurisdiction of each government undertaking. A route run by, say, BEST is by
#: definition inside the Mumbai metropolitan region, even when its endpoints are
#: stop-level names ("Sion", "Kurla Depot") that no place gazetteer lists.
#: This is what lets the Maharashtra scope rule be *proved* rather than guessed.
OPERATOR_REGIONS: dict[str, str] = {
    "BEST": "Mumbai",
    "TMT": "Thane",
    "PMPML": "Pune",
    "NMMT": "Navi Mumbai",
    "KDMT": "Kalyan",
    "MBMT": "Mira-Bhayander",
    "MSRTC": "Maharashtra",
}


def operator_jurisdiction(operator_code: str) -> str:
    """The Maharashtra city/region an undertaking serves ('' if unknown)."""
    return OPERATOR_REGIONS.get((operator_code or "").upper(), "")


def canonical_place(name: str | None) -> str:
    """Return the canonical display form of a Maharashtra place (or '')."""
    key = normalize_place(name)
    return MAHARASHTRA_PLACES.get(key, "")


def in_maharashtra(name: str | None) -> bool | None:
    """``True`` / ``False`` if the place is known, ``None`` if unknown."""
    key = normalize_place(name)
    if not key:
        return None
    if key in MAHARASHTRA_PLACES:
        return True
    if key in NON_MAHARASHTRA_PLACES:
        return False
    for suffix in (" maharashtra", " mh", " india"):
        if key.endswith(suffix) and key[: -len(suffix)] in MAHARASHTRA_PLACES:
            return True
    if normalize_text(name).endswith("maharashtra"):
        return True
    return None


def out_of_state(name: str | None) -> str | None:
    """State code when the place is a known non-Maharashtra location."""
    return NON_MAHARASHTRA_PLACES.get(normalize_place(name))


def scope_of(from_place: str | None, to_place: str | None,
             source_in_mh: bool = False) -> str:
    """Classify a route against the "one endpoint in Maharashtra" rule.

    Returns ``maharashtra`` (at least one endpoint in MH), ``outside`` (both
    endpoints positively out of state) or ``unverified`` (endpoints not in the
    gazetteer - kept, but flagged).
    """
    a = in_maharashtra(from_place)
    b = in_maharashtra(to_place)
    if a or b:
        return "maharashtra"
    if a is False and b is False:
        return "outside"
    if source_in_mh:
        # The source query was bounded to Maharashtra (e.g. the OSM area
        # filter), so an unrecognised endpoint is still very likely in-state.
        return "maharashtra"
    return "unverified"


def scope_with_basis(from_place: str | None, to_place: str | None,
                     operator_code: str = "",
                     source_in_mh: bool = False) -> tuple[str, str]:
    """Scope plus the evidence behind it.

    Returns ``(classification, basis)`` where basis is one of
    ``endpoint_gazetteer``, ``known_out_of_state``, ``operator_jurisdiction``,
    ``source_area_filter`` (the route was listed on a Maharashtra city page or
    came from an area-bounded query) or ``unknown``.
    """
    a = in_maharashtra(from_place)
    b = in_maharashtra(to_place)
    if a or b:
        return "maharashtra", "endpoint_gazetteer"
    if a is False and b is False:
        return "outside", "known_out_of_state"
    jurisdiction = operator_jurisdiction(operator_code)
    if jurisdiction:
        return "maharashtra", f"operator_jurisdiction:{jurisdiction}"
    if source_in_mh:
        return "maharashtra", "source_area_filter"
    return "unverified", "unknown"


def maharashtra_endpoints(from_place: str | None, to_place: str | None) -> list[str]:
    """Which endpoints are known to be in Maharashtra."""
    found = []
    if in_maharashtra(from_place):
        found.append("from")
    if in_maharashtra(to_place):
        found.append("to")
    return found


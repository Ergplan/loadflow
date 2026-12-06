"""Names for Transpower site codes used in the New Zealand cases.

Only codes we are confident about are named; any other code is shown as the
code itself (for example "BPT 110 kV")."""

NZ_SITES = {
    "ABY": "Albury", "ADD": "Addington", "APS": "Arthurs Pass", "ARG": "Argyle", "ASB": "Ashburton",
    "ASY": "Ashley", "AVI": "Aviemore", "BAL": "Balclutha", "BDE": "Brydone", "BEN": "Benmore",
    "BLN": "Blenheim", "BPD": "Bells Pond", "BRY": "Bromley", "CLH": "Castle Hill", "CML": "Cromwell",
    "COB": "Cobb", "COL": "Coleridge", "CUL": "Culverden", "CYD": "Clyde", "DOB": "Dobson",
    "EDN": "Edendale", "FKN": "Frankton", "GNY": "Glenavy", "GOR": "Gore", "GYM": "Greymouth",
    "HBK": "Highbank", "HKK": "Hokitika", "HOR": "Hororata", "HWB": "Halfway Bush", "IGH": "Inangahua",
    "INV": "Invercargill", "ISL": "Islington", "KAI": "Kaiapoi", "KIK": "Kikiwa", "KKA": "Kaikoura",
    "KUM": "Kumara", "LIV": "Livingstone", "MAN": "Manapouri", "MCH": "Murchison", "MLN": "Middleton",
    "MOT": "Motueka", "MPI": "Motupipi", "NMA": "North Makarewa", "NSY": "Naseby", "OAM": "Oamaru",
    "OHA": "Ohau A", "OT1": "Otira", "OHB": "Ohau B", "OHC": "Ohau C", "OPU": "Opuha", "ORO": "Orowaiti", "OTI": "Otira",
    "PAP": "Papanui", "RFN": "Reefton", "ROX": "Roxburgh", "SBK": "Southbrook", "SDN": "South Dunedin",
    "SPN": "Springston", "STK": "Stoke", "STU": "Studholme", "TIM": "Timaru", "TKA": "Tekapo A",
    "TKB": "Tekapo B", "TMK": "Temuka", "TWI": "Tiwai", "TWZ": "Twizel", "WPI": "Waipori",
    "WPR": "Waipara", "WPT": "Westport", "WTK": "Waitaki",
}


def site_of(name: str) -> str:
    return (name or "").strip()[:3].upper()


def display(name: str, kv: float) -> str:
    """'ROX---G1' at 11 kV -> 'Roxburgh 11 kV (G1)'."""
    code = site_of(name)
    rest = (name or "").strip()[3:].strip("-").replace("--", "-").strip("-")
    for v in (f"{kv:g}", "220", "110", "66", "33", "11"):
        if rest.startswith(v):
            rest = rest[len(v):].strip("-")
            break
    place = NZ_SITES.get(code, code)
    return f"{place} {kv:g} kV" + (f" ({rest})" if rest else "")

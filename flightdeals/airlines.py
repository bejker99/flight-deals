"""Nazwy linii lotniczych i typowe zasady bagażowe w NAJTAŃSZEJ taryfie ekonomicznej.

To wiedza ogólna, nie dane z konkretnej rezerwacji - taryfy się zmieniają, zawsze sprawdź przy zakupie.
Listy można nadpisać/rozszerzyć w config.toml w sekcji [baggage].
"""
from __future__ import annotations

NAMES = {
    # Azja / Bliski Wschód
    "CA": "Air China", "MU": "China Eastern", "CZ": "China Southern", "HU": "Hainan Airlines",
    "3U": "Sichuan Airlines", "CX": "Cathay Pacific", "KE": "Korean Air", "OZ": "Asiana",
    "NH": "ANA", "JL": "Japan Airlines", "VN": "Vietnam Airlines", "TG": "Thai Airways",
    "SQ": "Singapore Airlines", "MH": "Malaysia Airlines", "BR": "EVA Air", "CI": "China Airlines",
    "QR": "Qatar Airways", "EK": "Emirates", "EY": "Etihad", "TK": "Turkish Airlines",
    "WY": "Oman Air", "GF": "Gulf Air", "KU": "Kuwait Airways", "SV": "Saudia", "AI": "Air India",
    "UL": "SriLankan", "PR": "Philippine Airlines", "GA": "Garuda", "HY": "Uzbekistan Airways",
    "KC": "Air Astana", "OM": "MIAT Mongolian", "J2": "Azerbaijan Airlines", "PC": "Pegasus",
    "G9": "Air Arabia", "FZ": "flydubai", "XY": "flynas", "J9": "Jazeera Airways",
    "AK": "AirAsia", "D7": "AirAsia X", "FD": "Thai AirAsia", "VJ": "VietJet", "TR": "Scoot",
    "MM": "Peach", "7C": "Jeju Air", "LJ": "Jin Air", "TW": "T'way", "ZE": "Eastar Jet",
    "BX": "Air Busan", "9C": "Spring Airlines", "HO": "Juneyao", "IT": "Tigerair Taiwan",
    "6E": "IndiGo", "SL": "Thai Lion Air", "DD": "Nok Air", "VZ": "Thai Vietjet", "QH": "Bamboo Airways",
    "ZH": "Shenzhen Airlines", "MF": "Xiamen Airlines", "KN": "China United", "HX": "Hong Kong Airlines",
    "UO": "HK Express", "BI": "Royal Brunei", "MS": "EgyptAir", "ET": "Ethiopian",
    # Europa
    "LO": "LOT", "LH": "Lufthansa", "LX": "Swiss", "OS": "Austrian", "SN": "Brussels Airlines",
    "EN": "Air Dolomiti", "EW": "Eurowings", "AF": "Air France", "KL": "KLM", "AY": "Finnair",
    "SK": "SAS", "BA": "British Airways", "IB": "Iberia", "I2": "Iberia Express", "UX": "Air Europa",
    "VY": "Vueling", "AZ": "ITA Airways", "A3": "Aegean", "OA": "Olympic Air", "GQ": "Sky Express",
    "TP": "TAP Portugal", "EI": "Aer Lingus", "OK": "Czech Airlines", "RO": "Tarom", "FB": "Bulgaria Air",
    "JU": "Air Serbia", "OU": "Croatia Airlines", "BT": "airBaltic", "LG": "Luxair", "2L": "Helvetic",
    "WX": "CityJet", "LW": "Pascan", "N7": "Nordic Dynamic", "DY": "Norwegian", "D8": "Norwegian",
    "FR": "Ryanair", "RK": "Ryanair UK", "RR": "Buzz (Ryanair)", "AL": "Malta Air (Ryanair)",
    "W6": "Wizz Air", "W4": "Wizz Air Malta", "W9": "Wizz Air UK", "5W": "Wizz Air Abu Dhabi",
    "U2": "easyJet", "EC": "easyJet Europe", "DS": "easyJet Switzerland", "V7": "Volotea",
    "HV": "Transavia", "TO": "Transavia France", "LS": "Jet2", "4U": "Germanwings", "DE": "Condor",
    "X3": "TUIfly", "BY": "TUI", "E4": "Enter Air", "SM": "Air Cairo",
}

# Tanie linie: w najtańszej taryfie tylko mały bagaż pod siedzenie.
LOWCOST = {
    "FR", "RK", "RR", "AL", "W6", "W4", "W9", "5W", "U2", "EC", "DS", "VY", "V7", "HV", "TO", "LS",
    "EW", "PC", "DY", "D8", "AK", "D7", "FD", "Z2", "XJ", "QZ", "VJ", "TR", "MM", "7C", "LJ", "TW",
    "ZE", "BX", "9C", "HO", "IT", "G9", "3L", "XY", "F3", "J9", "OV", "6E", "SL", "DD", "VZ", "UO",
    "FZ",
}

# Linie, które na trasach dalekodystansowych zwykle mają w ekonomicznej 1 bagaż rejestrowany (20-30 kg).
FULL_BAG_LONGHAUL = {
    "CA", "MU", "CZ", "HU", "3U", "CX", "KE", "OZ", "NH", "JL", "VN", "TG", "SQ", "MH", "BR", "CI",
    "QR", "EK", "EY", "TK", "WY", "GF", "KU", "SV", "AI", "UL", "PR", "GA", "HY", "KC", "OM", "J2",
    "MS", "ET", "LO", "ZH", "MF", "HX", "BI", "QH",
}


def airline_name(code: str) -> str:
    if not code:
        return ""
    return NAMES.get(code.upper(), code)

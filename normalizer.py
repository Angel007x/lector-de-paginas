import json
from pathlib import Path

from adapters.adapter import normalize_events


BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"

OUTCOME_1X2_MAP = {
    "1": ["A"],
    "X": ["X"],
    "2": ["B"],
}

OUTCOME_DC_MAP = {
    "1X": ["A", "X"],
    "12": ["A", "B"],
    "2X": ["X", "B"],
    "X2": ["X", "B"],
}


def load_json(filename):
    path = DATA_DIR / filename

    with open(path, "r", encoding="utf-8") as file:
        return json.load(file)


def _map_betano_selections(raw_list, mapping):
    selections = []
    for sel in raw_list or []:
        if not isinstance(sel, dict):
            continue

        label = str(sel.get("nombre") or "").strip().upper()
        outcomes = mapping.get(label)
        raw_odds = sel.get("cuota")

        if not outcomes or raw_odds is None:
            continue

        try:
            odds_val = float(str(raw_odds).replace(",", "."))
        except (TypeError, ValueError):
            continue

        if odds_val <= 1.0:
            continue

        selections.append({
            "selection_id": str(sel.get("selection_id") or ""),
            "name": str(sel.get("nombre") or label).strip(),
            "odds": odds_val,
            "outcomes": outcomes,
            "status": "available",
        })

    return selections


def normalize_betano_events(raw_events):
    if not isinstance(raw_events, list):
        return []

    normalized = []
    for item in raw_events:
        if not isinstance(item, dict):
            continue

        equipos = item.get("equipos") or {}
        home = str(equipos.get("local") or "").strip()
        away = str(equipos.get("visitante") or "").strip()

        if (not home or not away) and " vs " in str(item.get("partido") or ""):
            parts = str(item["partido"]).split(" vs ", 1)
            home = home or parts[0].strip()
            away = away or parts[1].strip()

        if not home or not away:
            continue

        markets = []

        sels_1x2 = _map_betano_selections(item.get("resultado_partido"), OUTCOME_1X2_MAP)
        if sels_1x2:
            markets.append({
                "market_id": "40",
                "market_type": "1x2",
                "market_name": "Resultado del partido",
                "market_variant": "normal",
                "settlement_period": "REGULATION_90_MIN",
                "selections": sels_1x2,
            })

        sels_dc = _map_betano_selections(item.get("doble_oportunidad"), OUTCOME_DC_MAP)
        if sels_dc:
            markets.append({
                "market_id": "10114",
                "market_type": "double_chance",
                "market_name": "Doble oportunidad",
                "market_variant": "normal",
                "settlement_period": "REGULATION_90_MIN",
                "selections": sels_dc,
            })

        if not markets:
            continue

        normalized.append({
            "bookmaker": "Betano",
            "sport": "Fútbol",
            "event_id": str(item.get("event_id") or ""),
            "home": home,
            "away": away,
            "league": item.get("liga"),
            "start_time": item.get("fecha_inicio"),
            "url": item.get("url"),
            "settlement_period": "REGULATION_90_MIN",
            "markets": markets,
        })

    return normalized


def normalize_files():
    apuesta_total_raw = load_json("apuesta_total.json")
    bet365_raw = load_json("bet365.json")

    apuesta_total = normalize_events(
        apuesta_total_raw,
        "apuesta_total"
    )

    bet365 = normalize_events(
        bet365_raw,
        "bet365"
    )

    try:
        betano_raw = load_json("betano.json")
        betano = normalize_betano_events(betano_raw)
    except FileNotFoundError:
        betano = []

    all_events = apuesta_total + bet365 + betano

    return all_events


if __name__ == "__main__":
    events = normalize_files()

    output_path = DATA_DIR / "universal.json"

    with open(output_path, "w", encoding="utf-8") as file:
        json.dump(
            events,
            file,
            ensure_ascii=False,
            indent=2
        )

    print("===================================")
    print("NORMALIZACIÓN COMPLETADA")
    print("===================================")
    print(f"Apuesta Total: {len([e for e in events if e['bookmaker'] == 'Apuesta Total'])}")
    print(f"Bet365: {len([e for e in events if e['bookmaker'] == 'Bet365'])}")
    print(f"Betano: {len([e for e in events if e['bookmaker'] == 'Betano'])}")
    print(f"Total de eventos: {len(events)}")
    print(f"Archivo generado: {output_path}")
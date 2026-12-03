
from adapters.apuesta_total import clean_text, split_match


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


def parse_odds(value):
    try:
        odds = float(str(value).replace(",", "."))
        return odds if odds > 1 else None
    except (TypeError, ValueError):
        return None


def normalize_selections(raw_list, mapping, positional_mapping=None):

    selections = []

    for index, item in enumerate(raw_list or []):

        if not isinstance(item, dict):
            continue

        name = str(item.get("nombre") or "").strip()
        label = clean_text(name).upper()

        # Primero intentamos reconocer por nombre.
        outcomes = mapping.get(label)

        # Si el nombre viene vacío, usamos el orden
        # únicamente cuando conocemos su correspondencia.
        if not outcomes and positional_mapping:
            outcomes = positional_mapping.get(index)

        if not outcomes:
            continue

        odds = parse_odds(item.get("cuota"))

        if odds is None:
            continue

        selections.append({
            "selection_id": str(item.get("selection_id") or ""),
            "name": name,
            "outcomes": outcomes,
            "odds": odds,
            "status": "available"
        })

    return selections


def normalize_betano(event):

    equipos = event.get("equipos") or {}

    home = str(equipos.get("local") or "").strip()
    away = str(equipos.get("visitante") or "").strip()

    partido = str(event.get("partido") or "")

    if not home or not away:
        parsed_home, parsed_away = split_match(partido)
        home = home or parsed_home
        away = away or parsed_away

    markets = []

    # RESULTADO 1X2
    selections = normalize_selections(
        event.get("resultado_partido"),
        OUTCOME_1X2_MAP,
        positional_mapping={
            0: ["A"],
            1: ["X"],
            2: ["B"]
        }
    )

    if selections:
        markets.append({
            "market_type": "1X2",
            "market_variant": "normal",
            "market_id": "40",
            "market_name": "Resultado del partido",
            "settlement_period": "REGULATION_90_MIN",
            "selections": selections
        })

    # DOBLE OPORTUNIDAD
    # No asignamos resultados por posición sin conocer
    # la correspondencia real de las selecciones.
    selections = normalize_selections(
        event.get("doble_oportunidad"),
        OUTCOME_DC_MAP
    )

    if selections:
        markets.append({
            "market_type": "DOUBLE_CHANCE",
            "market_variant": "normal",
            "market_id": "10114",
            "market_name": "Doble oportunidad",
            "settlement_period": "REGULATION_90_MIN",
            "selections": selections
        })

    return {
        "bookmaker": "Betano",
        "event_id": str(event.get("event_id") or ""),
        "sport": event.get("deporte", "Fútbol"),
        "league": event.get("liga", ""),
        "match_name": partido,
        "home": home,
        "away": away,
        "start_time": event.get("fecha_inicio"),
        "event_status": "upcoming",
        "settlement_period": "REGULATION_90_MIN",
        "markets": markets
    }

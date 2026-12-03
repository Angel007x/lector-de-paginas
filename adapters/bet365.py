
from adapters.apuesta_total import (
    clean_text,
    split_match,
    classify_selection
)


def normalize_status(status):
    value = clean_text(status)

    if value in ("disponible", "available"):
        return "available"

    if value in ("suspendida", "suspendido", "suspended"):
        return "suspended"

    return "unavailable"


def parse_odds(value):
    try:
        odds = float(str(value).replace(",", "."))
        return odds if odds > 1 else None
    except (TypeError, ValueError):
        return None


def adapt_bet365_1x2(data, home, away, variant="normal"):
    """
    Admite tanto el formato antiguo como el nuevo formato.
    """

    if isinstance(data, list):
        odds_values = data
    elif isinstance(data, dict):
        definitions = [
            "cuota_local",
            "cuota_empate",
            "cuota_visitante"
        ]
        odds_values = [data.get(field) for field in definitions]
    else:
        return None

    definitions = [
        ("Gana " + home, ["A"]),
        ("Empate", ["X"]),
        ("Gana " + away, ["B"])
    ]

    selections = []

    for index, (name, outcomes) in enumerate(definitions):
        if index >= len(odds_values):
            continue

        odds = parse_odds(odds_values[index])

        if odds is None:
            continue

        selections.append({
            "selection_id": None,
            "name": name,
            "outcomes": outcomes,
            "odds": odds,
            "status": "available"
        })

    # Evitamos generar mercados incompletos
    if len(selections) != 3:
        return None

    return {
        "market_type": "1X2",
        "market_variant": variant,
        "market_id": None,
        "market_name": (
            "Supercuota"
            if variant == "supercuota"
            else "Resultado del partido"
        ),
        "settlement_period": "REGULATION_90_MIN",
        "selections": selections
    }


def adapt_bet365_double_chance(data, home, away):

    if not isinstance(data, list):
        return None

    etiqueta_map = {
        "1X": ["A", "X"],
        "X2": ["X", "B"],
        "12": ["A", "B"]
    }

    selections = []

    for item in data:

        if not isinstance(item, dict):
            continue

        status = normalize_status(
            item.get("estado", "Disponible")
        )

        if status != "available":
            continue

        odds = parse_odds(
            item.get(
                "cuota_decimal",
                item.get("odds")
            )
        )

        if odds is None:
            continue

        name = (
            item.get("seleccion")
            or item.get("name")
            or item.get("etiqueta")
            or ""
        )

        etiqueta = str(
            item.get("etiqueta", "")
        ).strip().upper()

        outcomes = (
            etiqueta_map.get(etiqueta)
            or classify_selection(name, home, away)
        )

        if len(outcomes) != 2:
            continue

        selections.append({
            "selection_id": item.get("selection_id"),
            "name": name,
            "outcomes": outcomes,
            "odds": odds,
            "status": status
        })

    if not selections:
        return None

    return {
        "market_type": "DOUBLE_CHANCE",
        "market_variant": "normal",
        "market_id": None,
        "market_name": "Doble oportunidad",
        "settlement_period": "REGULATION_90_MIN",
        "selections": selections
    }


def normalize_bet365(event):

    home = event.get("local", "")
    away = event.get("visitante", "")
    partido = event.get("partido", "")

    if not home or not away:
        home, away = split_match(partido)

    markets = []

    # 1. Resultado normal: formato nuevo y antiguo
    resultado = event.get("cuotas")

    if resultado is None:
        resultado = event.get("resultado_partido")

    market = adapt_bet365_1x2(
        resultado,
        home,
        away,
        variant="normal"
    )

    if market:
        markets.append(market)

    # 2. Supercuotas: formato antiguo
    market = adapt_bet365_1x2(
        event.get("resultado_final_cuotas_mejoradas"),
        home,
        away,
        variant="supercuota"
    )

    if market:
        markets.append(market)

    # 3. Doble oportunidad
    market = adapt_bet365_double_chance(
        event.get("doble_oportunidad"),
        home,
        away
    )

    if market:
        markets.append(market)

    return {
        "bookmaker": "Bet365",
        "event_id": str(event.get("FI", "")),
        "sport": event.get("deporte", "Fútbol"),
        "league": event.get("liga", ""),
        "match_name": partido or f"{home} vs {away}",
        "home": home,
        "away": away,
        "start_time": event.get("horario") or event.get("fecha"),
        "event_status": "upcoming",
        "settlement_period": "REGULATION_90_MIN",
        "markets": markets
    }

from adapters.apuesta_total import (
    clean_text,
    split_match,
    classify_selection
)


def normalize_status(status):
    value = clean_text(status)

    if value == "disponible":
        return "available"

    if value in ("suspendida", "suspendido"):
        return "suspended"

    return "unavailable"


def adapt_bet365_1x2(data, home, away, variant="normal"):
    if not isinstance(data, dict):
        return None

    status = normalize_status(data.get("estado"))
    if status != "available":
        return None

    definitions = [
        ("cuota_local", "Gana " + home, ["A"]),
        ("cuota_empate", "Empate", ["X"]),
        ("cuota_visitante", "Gana " + away, ["B"])
    ]

    selections = []

    for field, name, outcomes in definitions:
        try:
            odds = float(data.get(field))
        except (TypeError, ValueError):
            continue

        if odds <= 1:
            continue

        selections.append({
            "selection_id": None,
            "name": name,
            "outcomes": outcomes,
            "odds": odds,
            "status": status
        })

    if not selections:
        return None

    market_name = "Supercuota" if variant == "supercuota" else "Resultado del partido"

    return {
        "market_type": "1X2",
        "market_variant": variant,
        "market_id": None,
        "market_name": market_name,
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

        status = normalize_status(item.get("estado", "Disponible"))
        if status != "available":
            continue

        try:
            odds = float(
                item.get(
                    "cuota_decimal",
                    item.get("odds")
                )
            )
        except (TypeError, ValueError):
            continue

        if odds <= 1:
            continue

        name = (
            item.get("seleccion")
            or item.get("name")
            or ""
        )

        # Priorizamos la etiqueta exacta del JSON ("1X", "X2", "12") y usamos classify_selection como respaldo
        etiqueta = str(item.get("etiqueta", "")).strip().upper()
        outcomes = etiqueta_map.get(etiqueta) or classify_selection(name, home, away)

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

    # 1. Resultado normal
    market = adapt_bet365_1x2(
        event.get("resultado_partido"),
        home,
        away,
        variant="normal"
    )
    if market:
        markets.append(market)

    # 2. Supercuota / Cuotas mejoradas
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
        "match_name": partido,
        "home": home,
        "away": away,
        "start_time": event.get("fecha"),
        "event_status": "upcoming",
        "settlement_period": "REGULATION_90_MIN",
        "markets": markets
    }
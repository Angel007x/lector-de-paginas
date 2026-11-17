
import re
import unicodedata


def clean_text(value):
    value = str(value or "").strip().lower()
    value = unicodedata.normalize("NFKD", value)
    value = "".join(
        c for c in value
        if not unicodedata.combining(c)
    )
    value = re.sub(r"[^a-z0-9]+", " ", value)
    return " ".join(value.split())


def split_match(partido):
    for separator in (" vs ", " v ", " vs. "):
        if separator in partido.lower():
            parts = re.split(
                re.escape(separator),
                partido,
                maxsplit=1,
                flags=re.IGNORECASE
            )
            if len(parts) == 2:
                return parts[0].strip(), parts[1].strip()

    return "", ""


def classify_selection(name, home, away):
    selection = clean_text(name)
    h = clean_text(home)
    a = clean_text(away)

    outcomes = []

    has_home = bool(h and h in selection)
    has_away = bool(a and a in selection)
    has_draw = (
        "empate" in selection
        or selection in ("x", "draw")
    )

    if has_home:
        outcomes.append("A")

    if has_draw:
        outcomes.append("X")

    if has_away:
        outcomes.append("B")

    return outcomes


def adapt_market(market, market_type, variant, home, away):
    if not isinstance(market, dict):
        return None

    selections = []

    for selection in market.get("cuotas") or []:
        try:
            odds = float(selection.get("cuota"))
        except (TypeError, ValueError):
            continue

        if odds <= 1:
            continue

        name = selection.get("nombre", "")
        outcomes = classify_selection(name, home, away)

        if not outcomes:
            continue

        selections.append({
            "selection_id": selection.get("selection_id"),
            "name": name,
            "outcomes": outcomes,
            "odds": odds,
            "status": "available"
        })

    if not selections:
        return None

    return {
        "market_type": market_type,
        "market_variant": variant,
        "market_id": market.get("market_id"),
        "market_name": market.get("nombre"),
        "settlement_period": "REGULATION_90_MIN",
        "selections": selections
    }


def normalize_apuesta_total(event):
    partido = event.get("partido", "")
    home, away = split_match(partido)

    markets = []

    definitions = [
        ("resultado_partido", "1X2", "normal"),
        ("resultado_partido_supercuota", "1X2", "supercuota"),
        ("doble_oportunidad", "DOUBLE_CHANCE", "normal")
    ]

    for field, market_type, variant in definitions:
        market = adapt_market(
            event.get(field),
            market_type,
            variant,
            home,
            away
        )

        if market:
            markets.append(market)

    return {
        "bookmaker": "Apuesta Total",
        "event_id": str(event.get("event_id", "")),
        "sport": event.get("deporte", ""),
        "league": event.get("liga", ""),
        "match_name": partido,
        "home": home,
        "away": away,
        "start_time": event.get("fecha_inicio"),
        "event_status": event.get("estado"),
        "settlement_period": "REGULATION_90_MIN",
        "markets": markets
    }

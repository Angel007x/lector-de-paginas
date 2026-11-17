
import re
import unicodedata
from collections import defaultdict


def normalize_team(name):
    """
    Normaliza nombres para comparar equipos.
    Ignora tildes, mayúsculas y puntuación.
    """
    if not name:
        return ""

    name = str(name).lower().strip()

    name = unicodedata.normalize("NFKD", name)
    name = "".join(
        char for char in name
        if not unicodedata.combining(char)
    )

    name = re.sub(r"[^a-z0-9]+", " ", name)

    return " ".join(name.split())


def event_key(home, away):
    """
    Genera una clave independiente de la orientación.
    """
    team_a = normalize_team(home)
    team_b = normalize_team(away)

    if not team_a or not team_b:
        return None

    if team_a == team_b:
        return None

    return tuple(sorted((team_a, team_b)))


def reverse_outcomes(outcomes):
    """
    Invierte los resultados cuando cambia la orientación.

    A = local
    X = empate
    B = visitante
    """
    mapping = {
        "A": "B",
        "X": "X",
        "B": "A"
    }

    return [
        mapping[outcome]
        for outcome in outcomes
        if outcome in mapping
    ]


def orient_event(event, reference_home, reference_away):
    """
    Adapta la orientación de un evento a la del primer evento
    encontrado para ese partido.
    """
    event_home = normalize_team(event.get("home"))
    reference_home_norm = normalize_team(reference_home)

    if event_home == reference_home_norm:
        return event

    # Copiamos para no modificar el JSON original.
    oriented = dict(event)
    oriented["markets"] = []

    for market in event.get("markets", []):
        new_market = dict(market)
        new_market["selections"] = []

        for selection in market.get("selections", []):
            new_selection = dict(selection)

            new_selection["outcomes"] = reverse_outcomes(
                selection.get("outcomes", [])
            )

            new_market["selections"].append(new_selection)

        oriented["markets"].append(new_market)

    oriented["home"] = reference_home
    oriented["away"] = reference_away

    return oriented


def match_events(events):
    """
    Agrupa eventos de todas las casas de apuestas.

    No utiliza fechas, ligas ni IDs externos.
    """
    grouped = {}

    for event in events:
        home = event.get("home", "")
        away = event.get("away", "")

        key = event_key(home, away)

        if key is None:
            continue

        bookmaker = event.get("bookmaker", "").strip()

        if not bookmaker:
            continue

        if key not in grouped:
            grouped[key] = {
                "event_key": key,
                "sport": event.get("sport", ""),
                "home": home,
                "away": away,
                "bookmakers": {}
            }

        reference = grouped[key]

        oriented = orient_event(
            event,
            reference["home"],
            reference["away"]
        )

        if bookmaker not in reference["bookmakers"]:
            reference["bookmakers"][bookmaker] = []

        reference["bookmakers"][bookmaker].append(oriented)

    results = []

    for event in grouped.values():

        # Evitar partidos encontrados en una sola casa.
        if len(event["bookmakers"]) < 2:
            continue

        results.append(event)

    return results


def print_matches(matches):
    print("\n" + "=" * 65)
    print(f"PARTIDOS COINCIDENTES: {len(matches)}")
    print("=" * 65)

    for match in matches:
        print(
            f"\n{match['home']} vs {match['away']}"
        )

        for bookmaker, events in match["bookmakers"].items():

            market_count = sum(
                len(event.get("markets", []))
                for event in events
            )

            selection_count = sum(
                len(market.get("selections", []))
                for event in events
                for market in event.get("markets", [])
            )

            print(
                f"  {bookmaker}: "
                f"{market_count} mercados, "
                f"{selection_count} selecciones"
            )


if __name__ == "__main__":
    from normalizer import normalize_files

    events = normalize_files()

    matches = match_events(events)

    print_matches(matches)

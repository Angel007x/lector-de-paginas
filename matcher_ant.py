
import re
import unicodedata
from collections import defaultdict


STOP_WORDS = {
    "fc", "cf", "cd", "ca", "ac", "as", "sc", "sd", "ud", "rc", "rcd",
    "fk", "sk", "bk", "nk", "ssc", "us", "ss", "afc", "cfc", "club", "de", "del", "la", "el", "los", "las"
}

TEAM_ALIASES = {
    "psg": "paris saint germain",
    "paris sg": "paris saint germain",
    "man utd": "manchester united",
    "man united": "manchester united",
    "man city": "manchester city",
    "inter milan": "internazionale",
    "inter": "internazionale",
    "atletico madrid": "atletico de madrid",
    "atletico": "atletico de madrid",

    # Nuevas equivalencias
    "sporting cristal": "sporting cristal",
    "universitario de deportes": "universitario",
}

def normalize_team(name):
    """
    Normaliza nombres para comparar equipos.
    Ignora tildes, mayúsculas, puntuación y siglas/prefijos comunes.
    """
    if not name:
        return ""

    text = str(name).lower().strip()
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = re.sub(r"[^a-z0-9]+", " ", text)
    text = " ".join(text.split())

    if text in TEAM_ALIASES:
        text = TEAM_ALIASES[text]

    tokens = [tok for tok in text.split() if tok not in STOP_WORDS]
    cleaned = " ".join(tokens) if tokens else text

    return TEAM_ALIASES.get(cleaned, cleaned)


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

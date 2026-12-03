
from adapters.apuesta_total import normalize_apuesta_total
from adapters.bet365 import normalize_bet365
from adapters.betano import normalize_betano


ADAPTERS = {
    "apuesta_total": normalize_apuesta_total,
    "bet365": normalize_bet365,
    "betano": normalize_betano
}


def normalize_events(events, bookmaker):

    adapter = ADAPTERS.get(bookmaker.lower())

    if adapter is None:
        raise ValueError(
            f"No existe adaptador para: {bookmaker}"
        )

    if not isinstance(events, list):
        raise ValueError("Los eventos deben estar en una lista")

    normalized = []

    for event in events:

        if not isinstance(event, dict):
            continue

        try:

            result = adapter(event)

            if result.get("home") and result.get("away"):
                normalized.append(result)

        except Exception as error:

            print(
                f"Error normalizando {bookmaker}: {error}"
            )

    return normalized

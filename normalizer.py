
import json
from pathlib import Path

from adapters.adapter import normalize_events


BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"


def load_json(filename):

    path = DATA_DIR / filename

    with open(path, "r", encoding="utf-8") as file:
        return json.load(file)


def normalize_files():

    apuesta_total = normalize_events(
        load_json("apuesta_total.json"),
        "apuesta_total"
    )

    bet365 = normalize_events(
        load_json("bet365.json"),
        "bet365"
    )

    betano = normalize_events(
        load_json("betano.json"),
        "betano"
    )

    return apuesta_total + bet365 + betano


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

    print("\nNORMALIZACIÓN COMPLETADA")

    for bookmaker in (
        "Apuesta Total",
        "Bet365",
        "Betano"
    ):

        count = sum(
            1 for event in events
            if event["bookmaker"] == bookmaker
        )

        print(f"{bookmaker}: {count}")

    print(f"Total de eventos: {len(events)}")
    print(f"Archivo generado: {output_path}")

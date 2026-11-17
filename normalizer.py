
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

    all_events = apuesta_total + bet365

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
    print(f"Total de eventos: {len(events)}")
    print(f"Archivo generado: {output_path}")

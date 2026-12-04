import re
import unicodedata


MIN_SUBSTRING_LEN = 6


def team_signature(name):
    """
    Genera una firma compacta en minúsculas sin tildes ni símbolos,
    omitiendo palabras de 3 o menos caracteres cuando existan palabras más largas.
    """
    if not name:
        return ""

    text = str(name).lower().strip()
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = re.sub(r"[^a-z0-9]+", " ", text).strip()

    words = text.split()
    if not words:
        return ""

    filtered = [w for w in words if len(w) > 3 or any(ch.isdigit() for ch in w)]
    base_words = filtered if filtered else words

    return "".join(base_words)


def teams_match(sig_a, sig_b, min_len=MIN_SUBSTRING_LEN):
    """
    Devuelve True si dos firmas de equipo coinciden exactamente
    o si una está contenida dentro de la otra con longitud mínima.
    """
    if not sig_a or not sig_b:
        return False

    if sig_a == sig_b:
        return True

    shorter, longer = (sig_a, sig_b) if len(sig_a) <= len(sig_b) else (sig_b, sig_a)
    if len(shorter) >= min_len and shorter in longer:
        return True

    return False


def find_matching_group_key(home_sig, away_sig, groups):
    """
    Busca si el par (home_sig, away_sig) coincide con algún grupo ya existente,
    en orientación directa o invertida.
    """
    for group_key, group in groups.items():
        ref_home_sig = group["_home_sig"]
        ref_away_sig = group["_away_sig"]

        direct = teams_match(home_sig, ref_home_sig) and teams_match(away_sig, ref_away_sig)
        swapped = teams_match(home_sig, ref_away_sig) and teams_match(away_sig, ref_home_sig)

        if direct or swapped:
            return group_key

    return None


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
        "B": "A",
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
    event_home_sig = team_signature(event.get("home"))
    ref_home_sig = team_signature(reference_home)
    ref_away_sig = team_signature(reference_away)

    if teams_match(event_home_sig, ref_home_sig):
        return event

    if not teams_match(event_home_sig, ref_away_sig):
        return event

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
    Agrupa eventos de todas las casas de apuestas usando firmas de equipos
    y coincidencia exacta o por subcadena con longitud mínima.
    """
    grouped = {}

    for event in events:
        home = event.get("home", "")
        away = event.get("away", "")

        home_sig = team_signature(home)
        away_sig = team_signature(away)

        if not home_sig or not away_sig or home_sig == away_sig:
            continue

        bookmaker = event.get("bookmaker", "").strip()
        if not bookmaker:
            continue

        matched_key = find_matching_group_key(home_sig, away_sig, grouped)

        if matched_key is None:
            canonical_pair = tuple(sorted((home_sig, away_sig)))
            matched_key = canonical_pair

            # Evitar colisión si dos pares distintos comparten la misma clave canónica
            suffix = 2
            while matched_key in grouped:
                matched_key = (*canonical_pair, f"#{suffix}")
                suffix += 1

            grouped[matched_key] = {
                "event_key": matched_key,
                "sport": event.get("sport", ""),
                "home": home,
                "away": away,
                "bookmakers": {},
                "_home_sig": home_sig,
                "_away_sig": away_sig,
            }

        reference = grouped[matched_key]

        oriented = orient_event(
            event,
            reference["home"],
            reference["away"],
        )

        if bookmaker not in reference["bookmakers"]:
            reference["bookmakers"][bookmaker] = []

        reference["bookmakers"][bookmaker].append(oriented)

    results = []

    for event in grouped.values():
        if len(event["bookmakers"]) < 2:
            continue

        clean_event = {k: v for k, v in event.items() if not k.startswith("_")}
        results.append(clean_event)

    return results


def print_matches(matches):
    print("\n" + "=" * 65)
    print(f"PARTIDOS COINCIDENTES: {len(matches)}")
    print("=" * 65)

    for match in matches:
        print(f"\n{match['home']} vs {match['away']}")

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
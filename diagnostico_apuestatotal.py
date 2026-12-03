
import asyncio
import json
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from browser_manager import BrowserManager
import unicodedata
from collections import defaultdict

# ==========================================
# CONFIGURACION
# ==========================================

URL_TODAY = (
    "https://www.apuestatotal.com/"
    "apuestas-deportivas/?fpath=/es-pe/spbkv3/sports/1"
)

URL_TOMORROW = (
    "https://www.apuestatotal.com/"
    "apuestas-deportivas/?fpath=/es-pe/spbkv3/sports/1/tomorrow"
)

EVENTS_ENDPOINT = "api/pulse/snapshot/events"

OUTPUT_FILE = "./data/diagnostico_ligas.json"


# ==========================================
# CONFIGURACION DE RELEVANCIA
# ==========================================

# Competiciones de reconocimiento internacional
ELITE_COMPETITIONS = {
    "premier league",
    "la liga",
    "serie a",
    "bundesliga",
    "ligue 1",
    "champions league",
    "uefa champions league",
    "europa league",
    "conference league",
    "brasileirao, serie a",
    "liga profesional",
    "liga mx",
    "primeira liga",
    "eredivisie",
    "mls",
    "libertadores",
    "copa libertadores",
    "copa sudamericana",
    "liga 1",
}

# Otras competiciones interesantes
IMPORTANT_COMPETITIONS = {
    "championship",
    "serie b",
    "ligue 2",
    "segunda division",
    "copa del rey",
    "copa fa",
    "copa de brasil",
    "copa argentina",
    "primera a",
    "ligapro primera a",
    "primera division",
    "japon - j-league 1",
    "corea - k-league 1",
    "super lig",
    "first division a",
    "scottish premiership",
    "liga profesional saudi",
    "liga a",
}

# Mercados futbolisticos importantes
IMPORTANT_COUNTRIES = {
    "inglaterra",
    "espana",
    "italia",
    "alemania",
    "francia",
    "brasil",
    "argentina",
    "mexico",
    "portugal",
    "paises bajos",
    "estados unidos",
    "colombia",
    "chile",
    "peru",
    "japon",
    "corea del sur",
    "turquia",
    "belgica",
}


def normalize_text(value):

    value = str(value or "").casefold().strip()

    value = unicodedata.normalize("NFD", value)

    return "".join(
        char for char in value
        if unicodedata.category(char) != "Mn"
    )


# ==========================================
# CLASIFICAR RELEVANCIA
# ==========================================

def classify_league(league):

    name = normalize_text(league["liga"])
    country = normalize_text(league["pais"])

    score = 0
    reasons = []

    # Indicador de Apuesta Total
    if league["is_top_league"]:

        score += 5
        reasons.append("Marcada como IsTopLeague")

    # Competiciones internacionalmente conocidas
    if name in {
        normalize_text(x)
        for x in ELITE_COMPETITIONS
    }:

        score += 5
        reasons.append("Competicion de reconocimiento internacional")

    # Competiciones nacionales relevantes
    elif name in {
        normalize_text(x)
        for x in IMPORTANT_COMPETITIONS
    }:

        score += 3
        reasons.append("Competicion nacional relevante")

    # País con mercado futbolístico importante
    if country in IMPORTANT_COUNTRIES:

        score += 2
        reasons.append("Pais con mercado futbolistico importante")

    # Competiciones internacionales
    if country in ("europa", "internacional"):

        score += 2
        reasons.append("Competicion internacional")

    # Mayor cantidad de partidos disponibles
    matches = league["partidos"]

    if matches >= 20:
        score += 2
        reasons.append("Amplia cantidad de partidos")

    elif matches >= 8:
        score += 1
        reasons.append("Cantidad moderada de partidos")

    # Categorías que requieren revisión
    excluded_terms = (
        "reserva",
        "juvenil",
        "sub 19",
        "sub-19",
        "sub 20",
        "sub-20",
        "sub 21",
        "sub-21",
        "u19",
        "u20",
        "u21",
        "desarrollo",
        "liga tdp",
    )

    is_women = any(
        word in name
        for word in ("femenina", "femenil", "mujeres", "women")
    )

    is_excluded = any(
        word in name
        for word in excluded_terms
    )

    if is_women:
        score -= 2
        reasons.append("Competicion femenina: revisar individualmente")

    if is_excluded:
        score -= 5
        reasons.append("Categoria juvenil o de reservas")

    # Clasificación
    if is_excluded or score <= 1:
        relevance = "baja"
        priority = 3

    elif score <= 4:
        relevance = "media"
        priority = 2

    elif score <= 7:
        relevance = "alta"
        priority = 2

    else:
        relevance = "muy_alta"
        priority = 1

    # Potencial estimado de comparación
    if is_excluded:
        comparison = "bajo"

    elif score >= 8:
        comparison = "muy_alto"

    elif score >= 5:
        comparison = "alto"

    elif score >= 2:
        comparison = "medio"

    else:
        comparison = "bajo"

    return {
        "prioridad_sugerida": priority,
        "relevancia": relevance,
        "interes_comparacion": comparison,
        "puntuacion": score,
        "motivos": reasons,
        "es_femenina": is_women,
        "es_categoria_inferior": is_excluded,
    }


# ==========================================
# GENERAR DIAGNOSTICO COMPLETO
# ==========================================

def generate_league_report(today_events, tomorrow_events):

    leagues = {}

    def register_events(events, date_type):

        for event in events:

            if str(event.get("SportId")) != "1":
                continue

            league_id = str(event.get("LeagueId", ""))

            if not league_id:
                continue

            if league_id not in leagues:

                leagues[league_id] = {
                    "league_id": league_id,
                    "liga": event.get("LeagueName"),
                    "pais": event.get("RegionName"),
                    "codigo_pais": event.get("RegionCode"),
                    "master_league_id": event.get("MasterLeagueId"),
                    "is_top_league": event.get("IsTopLeague", False),
                    "event_ids": set(),
                    "today_ids": set(),
                    "tomorrow_ids": set(),
                }

            league = leagues[league_id]

            event_id = str(event.get("_id"))

            league["event_ids"].add(event_id)

            if date_type == "hoy":
                league["today_ids"].add(event_id)

            else:
                league["tomorrow_ids"].add(event_id)

    register_events(today_events, "hoy")
    register_events(tomorrow_events, "manana")

    # ==========================================
    # GENERAR INFORME DE COMPETICIONES
    # ==========================================

    report = generate_league_report(
        today_events,
        tomorrow_events
    )

    with open(
        "./data/diagnostico_competiciones.json",
        "w",
        encoding="utf-8"
    ) as file:

        json.dump(
            report,
            file,
            ensure_ascii=False,
            indent=2
        )

    print("\n========== DIAGNOSTICO FINAL ==========")

    print(
        "Eventos de fútbol:",
        report["resumen"]["total_eventos_futbol"]
    )

    print(
        "Competiciones:",
        report["resumen"]["total_competiciones"]
    )

    print(
        "Prioridad 1:",
        report["resumen"]["prioridad_1"]
    )

    print(
        "Prioridad 2:",
        report["resumen"]["prioridad_2"]
    )

    print(
        "Prioridad 3:",
        report["resumen"]["prioridad_3"]
    )

    print("\n========== 15 COMPETICIONES RECOMENDADAS ==========")

    for league in report["competiciones"][:15]:

        print(
            f'{league["prioridad_sugerida"]} | '
            f'{league["partidos"]:3} partidos | '
            f'{league["pais"]} | '
            f'{league["liga"]} | '
            f'ID: {league["league_id"]} | '
            f'{league["interes_comparacion"]}'
        )

    print("\nJSON generado: data/diagnostico_competiciones.json")

    output = []

    for league in leagues.values():

        item = {
            "league_id": league["league_id"],
            "liga": league["liga"],
            "pais": league["pais"],
            "codigo_pais": league["codigo_pais"],
            "master_league_id": league["master_league_id"],
            "is_top_league": league["is_top_league"],
            "partidos": len(league["event_ids"]),
            "partidos_hoy": len(league["today_ids"]),
            "partidos_manana": len(league["tomorrow_ids"]),
        }

        item.update(classify_league(item))

        output.append(item)

    # Primero las más interesantes
    output.sort(
        key=lambda x: (
            x["prioridad_sugerida"],
            -x["puntuacion"],
            -x["partidos"],
            x["pais"] or "",
            x["liga"] or "",
        )
    )

    summary = {
        "total_eventos_futbol": sum(
            len(x["event_ids"])
            for x in leagues.values()
        ),
        "total_competiciones": len(output),
        "prioridad_1": sum(
            1 for x in output
            if x["prioridad_sugerida"] == 1
        ),
        "prioridad_2": sum(
            1 for x in output
            if x["prioridad_sugerida"] == 2
        ),
        "prioridad_3": sum(
            1 for x in output
            if x["prioridad_sugerida"] == 3
        ),
    }

    return {
        "fecha_diagnostico": datetime.now().isoformat(),
        "resumen": summary,
        "competiciones": output,
    }


captured_events = None


# ==========================================
# CAPTURAR SNAPSHOT
# ==========================================

async def monitor_response(response):

    global captured_events

    if EVENTS_ENDPOINT not in response.url:
        return

    if response.status != 200:
        return

    try:
        captured_events = await response.json()
    except Exception as error:
        print("Error leyendo snapshot:", error)


# ==========================================
# ENCONTRAR EVENTOS
# ==========================================

def find_event_list(data):

    if isinstance(data, list):

        if data and isinstance(data[0], dict):

            if "_id" in data[0] and "StartEventDate" in data[0]:
                return data

        for item in data:

            result = find_event_list(item)

            if result is not None:
                return result

    elif isinstance(data, dict):

        for value in data.values():

            result = find_event_list(value)

            if result is not None:
                return result

    return None


# ==========================================
# NORMALIZAR VALORES
# ==========================================

def clean(value):

    if isinstance(value, dict):
        return {
            str(k): clean(v)
            for k, v in value.items()
        }

    if isinstance(value, list):
        return [clean(v) for v in value[:5]]

    if value is None or isinstance(
        value, (str, int, float, bool)
    ):
        return value

    return str(value)


def get_league_id(event):

    for key in (
        "LeagueId",
        "LeagueID",
        "CompetitionId",
        "TournamentId"
    ):
        if event.get(key) is not None:
            return event[key]

    return None


def get_league_name(event):

    value = event.get("LeagueName", "")

    if isinstance(value, dict):
        return (
            value.get("ES-PE")
            or value.get("ES")
            or next(iter(value.values()), "")
        )

    return str(value or "")


def get_participants(event):

    participants = event.get("Participants", [])

    names = []

    if isinstance(participants, list):

        for participant in participants[:2]:

            if isinstance(participant, dict):
                names.append(
                    participant.get("Name", "")
                )

    return " vs ".join(names)


# ==========================================
# GENERAR DIAGNOSTICO
# ==========================================


def analyze_events(all_events):

    leagues = {}

    for event in all_events:

        if str(event.get("SportId")) == "1":

            print("\n========== EJEMPLO FUTBOL ==========")

            print(json.dumps(
                event,
                ensure_ascii=False,
                indent=2
            ))

            break

        league_name = get_league_name(event) or "SIN NOMBRE"
        league_id = get_league_id(event)

        sport_name = str(event.get("SportName", ""))
        sport_id = str(event.get("SportId", ""))

        key = (
            str(league_id)
            if league_id is not None
            else league_name
        )

        if key not in leagues:

            leagues[key] = {
                "league_id": league_id,
                "league_name": league_name,
                "sport_name": sport_name,
                "sport_id": sport_id,
                "total_partidos": 0,
                "ejemplo_partido": get_participants(event),
                "campos_disponibles": sorted(event.keys())
            }

        leagues[key]["total_partidos"] += 1

    return sorted(
        leagues.values(),
        key=lambda x: -x["total_partidos"]
    )



def football_diagnostic(events):

    leagues = {}

    for event in events:

        if str(event.get("SportId")) != "1":
            continue

        league_id = str(event.get("LeagueId", ""))

        if not league_id:
            continue

        if league_id not in leagues:

            leagues[league_id] = {
                "league_id": league_id,
                "league": event.get("LeagueName"),
                "country": event.get("RegionName"),
                "country_code": event.get("RegionCode"),
                "master_league_id": event.get("MasterLeagueId"),
                "league_group_id": event.get("LeagueGroupId"),
                "is_top_league": event.get("IsTopLeague"),
                "matches": 0
            }

        leagues[league_id]["matches"] += 1

    leagues = list(leagues.values())

    # Ligas destacadas
    top_leagues = [
        x for x in leagues
        if x["is_top_league"] is True
    ]

    # Agrupar por país
    countries = {}

    for league in leagues:

        country = league["country"] or "Desconocido"

        countries.setdefault(country, []).append(
            league["league"]
        )

    # Agrupar por MasterLeagueId
    masters = {}

    for league in leagues:

        master = str(league["master_league_id"])

        masters.setdefault(master, []).append(
            league["league"]
        )

    return {
        "total_ligas_futbol": len(leagues),
        "total_top_leagues": len(top_leagues),
        "top_leagues": top_leagues,
        "countries": countries,
        "master_groups": {
            key: value
            for key, value in masters.items()
            if len(value) > 1
        }
    }


# ==========================================
# MAIN
# ==========================================

async def main():

    global captured_events

    browser = BrowserManager()

    all_events = []
    response_tasks = set()

    try:

        await browser.start()

        page = await browser.context.new_page()

        async def schedule_response(response):

            task = asyncio.create_task(
                monitor_response(response)
            )

            response_tasks.add(task)
            task.add_done_callback(response_tasks.discard)

        page.on("response", schedule_response)

        for label, url in (
            ("HOY", URL_TODAY),
            ("MANANA", URL_TOMORROW)
        ):

            print(f"\nCapturando {label}...")

            captured_events = None

            await page.goto(
                url,
                wait_until="domcontentloaded"
            )

            deadline = asyncio.get_running_loop().time() + 30

            while (
                captured_events is None
                and asyncio.get_running_loop().time() < deadline
            ):
                await asyncio.sleep(0.25)

            if response_tasks:
                await asyncio.gather(
                    *list(response_tasks),
                    return_exceptions=True
                )

            if captured_events is None:
                print(f"No se recibió snapshot de {label}")
                continue

            events = find_event_list(captured_events)

            if events is None:
                print(f"No se encontró lista de {label}")
                continue

            print(f"Eventos encontrados: {len(events)}")

            all_events.extend(events)

        # Eliminar duplicados
        unique = {
            str(event["_id"]): event
            for event in all_events
        }

        all_events = list(unique.values())

        leagues = analyze_events(all_events)
                # ==========================================
        # EXTRAER UN EVENTO COMPLETO DE FUTBOL
        # ==========================================

        football_sample = next(
            (
                event for event in all_events
                if str(event.get("SportId")) == "1"
            ),
            None
        )

        if football_sample:

            print("\n========== EVENTO COMPLETO ==========")

            print(json.dumps(
                football_sample,
                ensure_ascii=False,
                indent=2
            ))

        else:
            print("No se encontraron eventos de fútbol.")

        report = {
            "fecha_diagnostico": datetime.now().isoformat(),
            "total_eventos": len(all_events),
            "total_competiciones": len(leagues),
            "competiciones": leagues
        }

        Path(OUTPUT_FILE).parent.mkdir(
            parents=True,
            exist_ok=True
        )

        with open(
            OUTPUT_FILE,
            "w",
            encoding="utf-8"
        ) as file:

            json.dump(
                report,
                file,
                ensure_ascii=False,
                indent=2
            )

        print("\n========== DIAGNOSTICO ==========")
        print("Eventos:", len(all_events))
        print("Competiciones:", len(leagues))

        print("\n========== RESUMEN DE COMPETICIONES ==========")

        for league in leagues:

            print(
                f'{league["total_partidos"]:3} partidos | '
                f'{league["league_name"]} | '
                f'LeagueId: {league["league_id"]} | '
                f'Sport: {league["sport_name"]} | '
                f'SportId: {league["sport_id"]}'
            )

        print("\nTotal eventos:", len(all_events))
        print("Total competiciones:", len(leagues))


        diagnostic = football_diagnostic(all_events)

        with open(
            "./data/diagnostico_futbol.json",
            "w",
            encoding="utf-8"
        ) as file:

            json.dump(
                diagnostic,
                file,
                ensure_ascii=False,
                indent=2
            )

        print("Diagnóstico de fútbol generado.")

    finally:

        if response_tasks:
            await asyncio.gather(
                *list(response_tasks),
                return_exceptions=True
            )

        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())

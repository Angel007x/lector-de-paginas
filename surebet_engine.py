
from itertools import combinations
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from math import isfinite


# ============================================================
# CONFIGURACION GENERAL
# ============================================================

VALID_OUTCOMES = {"A", "X", "B"}

DEFAULT_STAKE = Decimal("500.00")

PROFIT_EPSILON = Decimal("0.01")
STAKE_EPSILON = Decimal("0.001")

MONEY_PRECISION = Decimal("0.01")

SOLVER_EPSILON = 1e-10
VALIDATION_EPSILON = 1e-7
MAX_BETS = 3

EXPECTED_BOOKMAKERS = {
    "betano",
    "apuestatotal",
    "bet365"
}

# ============================================================
# UTILIDADES
# ============================================================


def normalize_bookmaker_name(name):

    return (
        safe_text(name)
        .lower()
        .replace(" ", "")
        .replace("_", "")
        .replace("-", "")
    )


def diagnose_bookmakers(match):

    bookmakers = safe_dict(
        match.get("bookmakers")
    )

    received = {
        normalize_bookmaker_name(name)
        for name in bookmakers
    }

    missing = EXPECTED_BOOKMAKERS - received

    return {
        "received": sorted(received),
        "missing": sorted(missing),
        "complete": not missing
    }


def to_decimal(value):

    try:

        if value is None or isinstance(value, bool):
            return None

        result = Decimal(str(value))

        if not result.is_finite():
            return None

        return result

    except (InvalidOperation, TypeError, ValueError):
        return None


def round_money(value):

    return Decimal(str(value)).quantize(
        MONEY_PRECISION,
        rounding=ROUND_HALF_UP
    )


def round_ratio(value):

    return Decimal(str(value)).quantize(
        Decimal("0.000001"),
        rounding=ROUND_HALF_UP
    )


def safe_list(value):

    return value if isinstance(value, (list, tuple)) else []


def safe_dict(value):

    return value if isinstance(value, dict) else {}


def safe_text(value, default=""):

    if value is None:
        return default

    return str(value).strip() or default


# ============================================================
# NORMALIZACION DE RESULTADOS
# ============================================================

def normalize_outcomes(value):

    if not isinstance(value, (list, tuple, set)):
        return set()

    outcomes = set()

    for outcome in value:

        if not isinstance(outcome, str):
            continue

        outcome = outcome.strip().upper()

        if outcome in VALID_OUTCOMES:
            outcomes.add(outcome)

    return outcomes


def has_complete_coverage(selections):

    covered = set()

    for selection in selections:

        covered.update(
            selection["outcomes"]
        )

    return covered == VALID_OUTCOMES


def compatible_settlement(selections):

    periods = {
        selection["settlement_period"]
        for selection in selections
    }

    return len(periods) == 1


# ============================================================
# IDENTIDAD DE LAS SELECCIONES
# ============================================================

def selection_identity(selection):

    return (

        selection["bookmaker"],

        selection["event_id"],

        selection["market_id"],

        selection["market_type"],

        selection["market_name"],

        selection["market_variant"],

        selection["selection_id"],

        selection["name"],

        str(selection["odds"]),

        tuple(sorted(selection["outcomes"])),

        selection["settlement_period"]

    )


# ============================================================
# RECOPILACION UNIVERSAL
# ============================================================

def collect_selections(match):

    selections = []

    match = safe_dict(match)

    bookmakers = safe_dict(
        match.get("bookmakers")
    )

    for bookmaker, events in bookmakers.items():

        bookmaker = safe_text(bookmaker)

        if not bookmaker:
            continue

        for event in safe_list(events):

            event = safe_dict(event)

            event_id = safe_text(
                event.get("event_id"),
                "unknown"
            )

            event_settlement = safe_text(
                event.get("settlement_period"),
                "REGULATION_90_MIN"
            )

            for market in safe_list(
                event.get("markets")
            ):

                market = safe_dict(market)

                market_id = safe_text(
                    market.get("market_id"),
                    "unknown"
                )

                market_type = safe_text(
                    market.get("market_type"),
                    "unknown"
                )

                market_name = safe_text(
                    market.get("market_name"),
                    "Mercado sin nombre"
                )

                market_variant = safe_text(
                    market.get("market_variant"),
                    "normal"
                )

                settlement = safe_text(
                    market.get("settlement_period"),
                    event_settlement
                )

                for selection in safe_list(
                    market.get("selections")
                ):

                    selection = safe_dict(selection)

                    # Validar cuota.

                    odds = to_decimal(
                        selection.get("odds")
                    )

                    if odds is None or odds <= 1:
                        continue

                    # Validar resultados cubiertos.

                    outcomes = normalize_outcomes(
                        selection.get("outcomes")
                    )

                    if not outcomes:
                        continue

                    # Si el estado está informado,
                    # debe estar disponible.

                    status = safe_text(
                        selection.get("status"),
                        ""
                    ).lower()

                    if status and status not in (
                        "available",
                        "disponible"
                    ):
                        continue

                    item = {

                        "bookmaker": bookmaker,

                        "event_id": event_id,

                        "market_id": market_id,

                        "market_type": market_type,

                        "market_name": market_name,

                        "market_variant": market_variant,

                        "selection_id": safe_text(
                            selection.get("selection_id"),
                            ""
                        ),

                        "name": safe_text(
                            selection.get("name"),
                            "Seleccion sin nombre"
                        ),

                        "odds": odds,

                        "outcomes": outcomes,

                        "settlement_period": settlement

                    }

                    selections.append(item)

    # Eliminar solamente duplicados exactos.

    unique = {}

    for selection in selections:

        identity = selection_identity(selection)

        unique[identity] = selection

    return list(unique.values())


# ============================================================
# SOLUCIONADOR DE SISTEMAS LINEALES
# GAUSS-JORDAN CON PIVOTEO
# ============================================================

def solve_linear_system(matrix, values):

    n = len(values)

    if n == 0 or len(matrix) != n:
        return None

    a = []

    for i in range(n):

        if len(matrix[i]) != n:
            return None

        a.append(

            [float(v) for v in matrix[i]]

            + [float(values[i])]

        )

    for col in range(n):

        pivot = max(

            range(col, n),

            key=lambda row: abs(a[row][col])

        )

        if abs(a[pivot][col]) < SOLVER_EPSILON:
            return None

        a[col], a[pivot] = a[pivot], a[col]

        divisor = a[col][col]

        for j in range(col, n + 1):

            a[col][j] /= divisor

        for row in range(n):

            if row == col:
                continue

            factor = a[row][col]

            for j in range(col, n + 1):

                a[row][j] -= factor * a[col][j]

    solution = [

        a[i][n]

        for i in range(n)

    ]

    if not all(isfinite(x) for x in solution):
        return None

    return solution


# ============================================================
# OPTIMIZADOR MATEMATICO
# ============================================================

def optimize_stakes(selections, total_stake=1.0):

    n = len(selections)

    if n not in (2, 3):
        return None

    if not has_complete_coverage(selections):
        return None

    if not compatible_settlement(selections):
        return None

    total_stake = float(total_stake)

    if not isfinite(total_stake) or total_stake <= 0:
        return None

    constraints = []

    # Retorno de cada resultado >= retorno minimo.

    for outcome in sorted(VALID_OUTCOMES):

        row = []

        for selection in selections:

            if outcome in selection["outcomes"]:

                row.append(
                    float(selection["odds"])
                )

            else:

                row.append(0.0)

        row.append(-1.0)

        constraints.append((row, 0.0))

    # Ninguna apuesta puede tener stake negativo.

    for i in range(n):

        row = [0.0] * (n + 1)

        row[i] = 1.0

        constraints.append((row, 0.0))

    # El capital total debe mantenerse constante.

    base_row = [1.0] * n + [0.0]

    best = None

    # Examinar los vertices posibles del problema.

    for active in combinations(constraints, n):

        matrix = [base_row]

        values = [total_stake]

        for row, value in active:

            matrix.append(row)

            values.append(value)

        solution = solve_linear_system(
            matrix,
            values
        )

        if solution is None:
            continue

        stakes = solution[:n]

        guaranteed_return = solution[n]

        if any(

            stake < -VALIDATION_EPSILON

            for stake in stakes

        ):
            continue

        if abs(sum(stakes) - total_stake) > 1e-6:
            continue

        # Recalcular los tres escenarios.

        returns = {}

        for outcome in VALID_OUTCOMES:

            returned = sum(

                stakes[i] * float(selection["odds"])

                for i, selection in enumerate(selections)

                if outcome in selection["outcomes"]

            )

            returns[outcome] = returned

        actual_minimum = min(returns.values())

        # Validar todas las restricciones.

        if actual_minimum + 1e-6 < guaranteed_return:
            continue

        if best is None or actual_minimum > best[
            "guaranteed_return"
        ]:

            best = {

                "stakes": [

                    max(0.0, stake)

                    for stake in stakes

                ],

                "returns": returns,

                "guaranteed_return": actual_minimum

            }

    if best is None:
        return None

    best["profit"] = (
        best["guaranteed_return"] - total_stake
    )

    return best


# ============================================================
# CONVERSION A IMPORTES REALES
# Y VALIDACION DESPUES DEL REDONDEO
# ============================================================

def finalize_opportunity(
    combination,
    result,
    total_stake
):

    total = to_decimal(total_stake)

    if total is None or total <= 0:
        return None

    total = round_money(total)

    stakes = []

    for ratio in result["stakes"]:

        amount = round_money(

            Decimal(str(ratio)) * total

        )

        stakes.append(amount)

    # Ajustar el redondeo para conservar el capital.

    difference = total - sum(stakes)

    if difference != 0:

        largest_index = max(

            range(len(stakes)),

            key=lambda i: stakes[i]

        )

        stakes[largest_index] += difference

    if sum(stakes) != total:
        return None

    # Todas las selecciones deben participar.

    if any(

        stake <= Decimal(str(STAKE_EPSILON))

        for stake in stakes

    ):
        return None

    if not has_complete_coverage(combination):
        return None

    if not compatible_settlement(combination):
        return None

    # Calcular retornos reales con las cuotas decimales.

    returns = {}

    for outcome in VALID_OUTCOMES:

        returned = Decimal("0")

        for i, selection in enumerate(combination):

            if outcome in selection["outcomes"]:

                returned += (

                    stakes[i] * selection["odds"]

                )

        returns[outcome] = round_money(returned)

    guaranteed_return = min(returns.values())

    profit = round_money(
        guaranteed_return - total
    )

    # Solo aceptar beneficios reales.

    if profit <= PROFIT_EPSILON:
        return None

    roi = (
        profit / total
    ) * Decimal("100")

    return {

        "stakes": stakes,

        "returns": returns,

        "guaranteed_return": guaranteed_return,

        "profit": profit,

        "roi": float(roi)

    }


# ============================================================
# BUSQUEDA UNIVERSAL DE COMBINACIONES
# ============================================================

def find_surebets(match, total_stake=DEFAULT_STAKE):

    selections = collect_selections(match)

    opportunities = []

    if len(selections) < 2:
        return opportunities

    # No se filtra por casa.
    # No se filtra por mercado.
    # No se filtra por variante.
    #
    # Se examinan todas las parejas y ternas
    # del universo de selecciones del partido.

    MAX_BETS = 5

    for number_of_bets in range(2, MAX_BETS + 1):

        for combination in combinations(
            selections,
            number_of_bets
        ):

            # Comprobar que cubren A, X y B.

            if not has_complete_coverage(combination):
                continue

            # Comprobar compatibilidad de liquidacion.

            if not compatible_settlement(combination):
                continue

            result = optimize_stakes(
                combination,
                total_stake=1.0
            )

            if result is None:
                continue

            # Validar importes y beneficio real.

            final = finalize_opportunity(
                combination,
                result,
                total_stake
            )

            if final is None:
                continue

            match_name = (

                safe_text(match.get("home"), "?")

                + " vs "

                + safe_text(match.get("away"), "?")

            )

            opportunities.append({

                "match": match_name,

                "total_stake": round_money(total_stake),

                "number_of_bets": number_of_bets,

                "outcomes": list(combination),

                "stakes": final["stakes"],

                "returns": final["returns"],

                "guaranteed_return": final[
                    "guaranteed_return"
                ],

                "profit": final["profit"],

                "roi": final["roi"]

            })

    # Primero mayor beneficio monetario.
    # En caso de empate, mayor ROI.

    opportunities.sort(

        key=lambda item: (

            item["profit"],

            item["roi"]

        ),

        reverse=True

    )

    return opportunities


# ============================================================
# IDENTIFICADOR ESTABLE DEL PARTIDO
# ============================================================

def stable_event_id(match_name):

    import hashlib

    return hashlib.sha256(
        match_name.encode("utf-8")
    ).hexdigest()[:20]


# ============================================================
# FORMATO PARA WEBSOCKETS E INDEX.HTML
# ============================================================


def find_surebets_for_match(match):

    opportunities = find_surebets(
        match,
        total_stake=DEFAULT_STAKE
    )

    formatted = []

    match_name = (
        safe_text(match.get("home"), "?")
        + " vs "
        + safe_text(match.get("away"), "?")
    )

    event_id = stable_event_id(match_name)

    for opportunity in opportunities:

        outcomes_formatted = []

        for i, selection in enumerate(
            opportunity["outcomes"]
        ):

            stake_amount = opportunity["stakes"][i]

            stake_ratio = (
                stake_amount / opportunity["total_stake"]
            )

            outcomes_formatted.append({

                "bookmaker": selection["bookmaker"],

                "market_name": selection["market_name"],

                "market_variant": selection["market_variant"],

                "option_name": selection["name"],

                "odds": float(selection["odds"]),

                "covered_outcomes": sorted(
                    selection["outcomes"]
                ),

                "stake_ratio": float(
                    round_ratio(stake_ratio)
                ),

                "stake_amount": float(stake_amount)

            })

        formatted.append({

            "event_id": event_id,

            "sport": safe_text(
                match.get("sport"),
                "Fútbol"
            ),

            "match_name": match_name,

            "market_type": "Arbitraje mult mercado",

            "roi": float(opportunity["roi"]),

            "profit": float(opportunity["profit"]),

            "guaranteed_return": float(
                opportunity["guaranteed_return"]
            ),

            "total_stake": float(
                opportunity["total_stake"]
            ),

            "number_of_bets": opportunity[
                "number_of_bets"
            ],

            "returns": {
                str(outcome): float(value)
                for outcome, value in opportunity["returns"].items()
            },

            "outcomes": outcomes_formatted

        })

    return formatted


# ============================================================
# DIAGNOSTICO DE COMBINACIONES
# ============================================================

def count_combinations(selections):

    total = len(selections)

    return {
        n: (
            __import__("math").comb(total, n)
            if total >= n else 0
        )
        for n in range(2, MAX_BETS + 1)
    }
# ============================================================
# ANALISIS GENERAL DE PARTIDOS
# ============================================================

def analyze_matches(matches, total_stake=DEFAULT_STAKE):

    all_opportunities = []

    total_selections = 0

    combination_totals = {
        n: 0
        for n in range(2, MAX_BETS + 1)
    }

    rejected_coverage = 0
    rejected_settlement = 0
    rejected_profit = 0
    rejected_finalization = 0

    matches = safe_list(matches)

    print("\n" + "=" * 70)
    print("DIAGNOSTICO DEL MOTOR SUREBET UNIVERSAL")
    print("=" * 70)

    print(f"Partidos recibidos: {len(matches)}")
    print(f"Maximo de apuestas por combinacion: {MAX_BETS}")
    print(f"Capital disponible: {total_stake}")

    for match_index, match in enumerate(matches, start=1):

        if not isinstance(match, dict):
            continue

        home = safe_text(match.get("home"), "?")
        away = safe_text(match.get("away"), "?")

        print("\n" + "-" * 65)
        print(f"[{match_index}/{len(matches)}] {home} vs {away}")
        print("-" * 65)

        # ----------------------------------------------------
        # VERIFICAR CASAS RECIBIDAS
        # ----------------------------------------------------

        bookmaker_diagnostic = diagnose_bookmakers(match)

        print("\nCASAS RECIBIDAS:")

        for bookmaker in bookmaker_diagnostic["received"]:
            print(f"  OK: {bookmaker}")

        if bookmaker_diagnostic["missing"]:

            print("\nCASAS NO RECIBIDAS:")

            for bookmaker in bookmaker_diagnostic["missing"]:
                print(f"  FALTA: {bookmaker}")

        # ----------------------------------------------------
        # RECOPILAR SELECCIONES
        # ----------------------------------------------------

        try:

            selections = collect_selections(match)

        except Exception as error:

            print(f"Error recopilando selecciones: {error}")
            continue

        total_selections += len(selections)

        print(
            f"\nSelecciones disponibles: {len(selections)}"
        )

        if not selections:
            print("No existen selecciones validas.")
            continue

        # ----------------------------------------------------
        # DISTRIBUCION POR CASA
        # ----------------------------------------------------

        bookmaker_counts = {}

        for selection in selections:

            bookmaker = selection["bookmaker"]

            bookmaker_counts[bookmaker] = (
                bookmaker_counts.get(bookmaker, 0) + 1
            )

        print("\nCASAS DE APUESTAS:")

        for bookmaker, count in bookmaker_counts.items():

            print(f"  {bookmaker}: {count} selecciones")

        # ----------------------------------------------------
        # DISTRIBUCION POR MERCADO
        # ----------------------------------------------------

        market_counts = {}

        for selection in selections:

            market_key = (
                selection["market_name"]
                + " ["
                + selection["market_variant"]
                + "]"
            )

            market_counts[market_key] = (
                market_counts.get(market_key, 0) + 1
            )

        print("\nMERCADOS:")

        for market, count in market_counts.items():

            print(f"  {market}: {count} selecciones")

        # ----------------------------------------------------
        # DISTRIBUCION DE COBERTURAS
        # ----------------------------------------------------

        coverage_counts = {}

        for selection in selections:

            coverage = "".join(
                sorted(selection["outcomes"])
            )

            coverage_counts[coverage] = (
                coverage_counts.get(coverage, 0) + 1
            )

        print("\nCOBERTURAS:")

        for coverage, count in coverage_counts.items():

            print(f"  {coverage}: {count} selecciones")

        # ----------------------------------------------------
        # COMBINACIONES POSIBLES
        # ----------------------------------------------------

        combination_counts = count_combinations(selections)

        print("\nCOMBINACIONES POSIBLES:")

        for n, count in combination_counts.items():

            combination_totals[n] += count

            print(
                f"  Combinaciones de {n}: {count:,}"
            )

        # ----------------------------------------------------
        # ANALISIS DE TODAS LAS COMBINACIONES
        # ----------------------------------------------------

        match_opportunities = []

        for number_of_bets in range(2, MAX_BETS + 1):

            if len(selections) < number_of_bets:
                continue

            print(
                f"\nAnalizando combinaciones de "
                f"{number_of_bets} apuestas..."
            )

            for combination in combinations(
                selections,
                number_of_bets
            ):

                # Comprobar cobertura A, X y B.

                if not has_complete_coverage(combination):

                    rejected_coverage += 1
                    continue

                # Comprobar liquidacion compatible.

                if not compatible_settlement(combination):

                    rejected_settlement += 1
                    continue

                # Optimizar distribucion del capital.

                result = optimize_stakes(
                    combination,
                    total_stake=1.0
                )

                if result is None:

                    rejected_profit += 1
                    continue

                # Validar importes reales y redondeo.

                final = finalize_opportunity(
                    combination,
                    result,
                    total_stake
                )

                if final is None:

                    rejected_finalization += 1
                    continue

                match_name = (
                    home + " vs " + away
                )

                opportunity = {

                    "match": match_name,

                    "total_stake": round_money(total_stake),

                    "number_of_bets": number_of_bets,

                    "outcomes": list(combination),

                    "stakes": final["stakes"],

                    "returns": final["returns"],

                    "guaranteed_return": (
                        final["guaranteed_return"]
                    ),

                    "profit": final["profit"],

                    "roi": final["roi"]

                }

                match_opportunities.append(opportunity)

        # ----------------------------------------------------
        # ORDENAR OPORTUNIDADES DEL PARTIDO
        # ----------------------------------------------------

        match_opportunities.sort(

            key=lambda item: (
                item["profit"],
                item["roi"]
            ),

            reverse=True

        )

        print("\nOPORTUNIDADES ENCONTRADAS:")

        if not match_opportunities:

            print(
                "  No se encontraron arbitrajes rentables."
            )

        else:

            for index, opportunity in enumerate(
                match_opportunities,
                start=1
            ):

                print(

                    f"  #{index} | "

                    f"Beneficio: "
                    f"{opportunity['profit']:.2f} | "

                    f"ROI: "
                    f"{opportunity['roi']:.4f}% | "

                    f"Apuestas: "
                    f"{opportunity['number_of_bets']}"

                )

        print(
            f"\nTotal del partido: "
            f"{len(match_opportunities)}"
        )

        all_opportunities.extend(match_opportunities)

    # ========================================================
    # ORDEN GLOBAL
    # ========================================================

    all_opportunities.sort(

        key=lambda item: (
            item["profit"],
            item["roi"]
        ),

        reverse=True

    )

    # ========================================================
    # RESUMEN GENERAL
    # ========================================================

    print("\n" + "=" * 70)
    print("RESUMEN GENERAL DEL DIAGNOSTICO")
    print("=" * 70)

    print(f"Partidos analizados: {len(matches)}")

    print(
        f"Selecciones disponibles: {total_selections}"
    )

    print("\nCOMBINACIONES EXAMINADAS:")

    total_combinations = 0

    for n, count in combination_totals.items():

        total_combinations += count

        print(
            f"  De {n} apuestas: {count:,}"
        )

    print(
        f"\nTotal de combinaciones: "
        f"{total_combinations:,}"
    )

    print("\nDESCARTES:")

    print(
        f"  Por cobertura: {rejected_coverage:,}"
    )

    print(
        f"  Por liquidacion: {rejected_settlement:,}"
    )

    print(
        f"  Por optimizacion: {rejected_profit:,}"
    )

    print(
        f"  Por validacion final: "
        f"{rejected_finalization:,}"
    )

    print("\nRESULTADOS:")

    print(
        f"  Oportunidades rentables: "
        f"{len(all_opportunities)}"
    )

    print("=" * 70)

    return all_opportunities
# ============================================================
# IMPRESION DE OPORTUNIDADES
# ============================================================

def print_opportunities(opportunities):

    opportunities = safe_list(opportunities)

    print("\n" + "=" * 70)

    print("RESULTADO DEL ANALISIS DE ARBITRAJE")

    print("=" * 70)

    if not opportunities:

        print(
            "\nNO SE ENCONTRARON OPORTUNIDADES RENTABLES."
        )

        return

    print(

        f"\nSE ENCONTRARON "

        f"{len(opportunities)} OPORTUNIDADES."

    )

    for index, opportunity in enumerate(
        opportunities,
        start=1
    ):

        print("\n" + "-" * 70)

        print(

            f"OPORTUNIDAD #{index}: "

            f"{opportunity['match']}"

        )

        print("-" * 70)

        print(

            f"Numero de apuestas: "

            f"{opportunity['number_of_bets']}"

        )

        print(

            f"Capital total: "

            f"{opportunity['total_stake']:.2f}"

        )

        for i, selection in enumerate(
            opportunity["outcomes"]
        ):

            print("\n" + "." * 55)

            print(

                f"{selection['bookmaker']} | "

                f"{selection['market_name']} "

                f"({selection['market_variant']})"

            )

            print(
                f"  Seleccion: {selection['name']}"
            )

            print(
                f"  Cuota: {selection['odds']}"
            )

            print(

                f"  Resultados cubiertos: "

                f"{', '.join(sorted(selection['outcomes']))}"

            )

            print(

                f"  Apostar: "

                f"{opportunity['stakes'][i]:.2f}"

            )

        print("\nRETORNOS POR ESCENARIO:")

        for outcome, value in opportunity["returns"].items():

            print(

                f"  Resultado {outcome}: "

                f"{value:.2f}"

            )

        print(

            f"\nRetorno minimo garantizado: "

            f"{opportunity['guaranteed_return']:.2f}"

        )

        print(

            f"BENEFICIO GARANTIZADO: "

            f"{opportunity['profit']:.2f}"

        )

        print(

            f"ROI: "

            f"{opportunity['roi']:.4f}%"

        )





# ============================================================
# EJECUCION PRINCIPAL
# ============================================================

if __name__ == "__main__":

    from normalizer import normalize_files

    from matcher import match_events

    print("\nCargando eventos...")

    events = normalize_files()

    events = safe_list(events)

    print(
        f"Eventos normalizados: {len(events)}"
    )

    print("\nEmparejando partidos...")

    matches = match_events(events)

    matches = safe_list(matches)

    print(
        f"Partidos emparejados: {len(matches)}"
    )

    print("\nIniciando motor de arbitraje...")

    opportunities = analyze_matches(

        matches,

        total_stake=DEFAULT_STAKE

    )

    print_opportunities(opportunities)

    print("\nAnalisis finalizado.")

    

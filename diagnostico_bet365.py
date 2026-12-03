
import os
import re
import json
import time
from pathlib import Path
from playwright.sync_api import sync_playwright


# ==========================================================
# CONFIGURACION
# ==========================================================

URL_BET365 = (
    "https://www.bet365.pe/#/AC/B1/C1/"
    "D1002/G40/J99/Q1/F%5E2002/"
)

RUTAS_BRAVE = [
    r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
    os.path.expandvars(
        r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\Application\brave.exe"
    ),
]

BRAVE = next(
    (ruta for ruta in RUTAS_BRAVE if os.path.exists(ruta)),
    None
)

TIEMPO_CARGA = 6000
MAX_SCROLLS = 20

SELECTORES_ANTERIORES = {
    "SELECTOR_PARTIDO": ".rrc-479",
    "SELECTOR_FECHA": ".rrc-4719",
    "SELECTOR_EQUIPOS": ".ycl-4e3329",
    "SELECTOR_CUOTAS": "[data-content]",
    "SELECTOR_HORARIO": ".ycl-0eff40",
    "SELECTOR_FECHA_TEXTO": ".ccu-a42f35",
    "SELECTOR_MENU_MERCADOS": 'nav.rct-c5c7e0[data-tier="3"]',
    "SELECTOR_BOTONES_MERCADO": "button.rct-351fa8",
}

TEXTO_DOBLE_OPORTUNIDAD = "Doble oportunidad"


# ==========================================================
# UTILIDADES
# ==========================================================

def titulo(texto):
    print("\n" + "=" * 65)
    print(texto)
    print("=" * 65)


def selector_clase(elemento):
    clases = elemento.get("classes", [])

    if not clases:
        return elemento.get("tag", "*")

    return elemento.get("tag", "*") + "".join(
        "." + clase for clase in clases
    )


# ==========================================================
# ANALISIS GENERAL DEL HTML
# ==========================================================

def analizar_html(pagina):

    return pagina.evaluate("""
    () => {

        const resultado = {
            partidos: [],
            fechas: [],
            equipos: [],
            horarios: [],
            menus: [],
            cuotas: []
        };

        const obtenerSelector = (elemento) => {

            const clases = [...elemento.classList];

            return {
                tag: elemento.tagName.toLowerCase(),
                classes: clases,
                selector: elemento.tagName.toLowerCase() +
                    clases.map(c => '.' + CSS.escape(c)).join('')
            };
        };

        // ==========================================
        // 1. BUSCAR ELEMENTOS QUE CONTIENEN CUOTAS
        // ==========================================

        const cuotas = [
            ...document.querySelectorAll('[data-content]')
        ];

        resultado.cuotas = cuotas.length;

        const candidatos = new Map();

        for (const cuota of cuotas) {

            let padre = cuota.parentElement;

            for (let nivel = 0; nivel < 9; nivel++) {

                if (!padre || padre === document.body) break;

                const cantidadCuotas =
                    padre.querySelectorAll('[data-content]').length;

                const texto = (padre.innerText || padre.textContent || '').trim();

                if (
                    cantidadCuotas >= 2 &&
                    texto.length > 10 &&
                    texto.length < 1500
                ) {

                    const selector = obtenerSelector(padre);

                    if (selector.classes.length > 0) {

                        const clave = selector.selector;

                        if (!candidatos.has(clave)) {
                            candidatos.set(clave, {
                                ...selector,
                                cantidad: 0,
                                cuotas: cantidadCuotas
                            });
                        }

                        candidatos.get(clave).cantidad++;
                    }
                }

                padre = padre.parentElement;
            }
        }

        resultado.partidos = [
            ...candidatos.values()
        ].sort((a, b) => {

            const puntuacionA =
                a.cantidad * 10 - Math.abs(a.cuotas - 3);

            const puntuacionB =
                b.cantidad * 10 - Math.abs(b.cuotas - 3);

            return puntuacionB - puntuacionA;
        }).slice(0, 15);

        // ==========================================
        // 2. BUSCAR FECHAS
        // ==========================================

        const patronFecha =
            /\\b(hoy|mañana|today|tomorrow|lunes|martes|miércoles|jueves|viernes|sábado|domingo)\\b|\\b\\d{1,2}\\s+(de\\s+)?[a-záéíóú]+\\b/i;

        const fechas = new Map();

        for (const elemento of document.querySelectorAll('*')) {

            if (elemento.children.length > 3) continue;

            const texto = (elemento.textContent || '').trim();

            if (
                texto.length > 3 &&
                texto.length < 60 &&
                patronFecha.test(texto)
            ) {

                const selector = obtenerSelector(elemento);

                if (selector.classes.length > 0) {

                    fechas.set(
                        selector.selector,
                        selector
                    );
                }
            }
        }

        resultado.fechas = [
            ...fechas.values()
        ].slice(0, 15);

        // ==========================================
        // 3. BUSCAR NOMBRES DE EQUIPOS
        // ==========================================

        const equipos = new Map();

        for (const elemento of document.querySelectorAll('*')) {

            if (elemento.children.length > 0) continue;

            const texto = (elemento.innerText || elemento.textContent || '').trim();

            if (
                texto.length < 2 ||
                texto.length > 45 ||
                /\\d/.test(texto) ||
                /^[0-9.,/\\-]+$/.test(texto)
            ) continue;

            const selector = obtenerSelector(elemento);

            if (selector.classes.length > 0) {

                const clave = selector.selector;

                if (!equipos.has(clave)) {
                    equipos.set(clave, {
                        ...selector,
                        cantidad: 0,
                        ejemplos: []
                    });
                }

                const item = equipos.get(clave);

                item.cantidad++;

                if (item.ejemplos.length < 3) {
                    item.ejemplos.push(texto);
                }
            }
        }

        resultado.equipos = [
            ...equipos.values()
        ].sort((a, b) => b.cantidad - a.cantidad)
         .slice(0, 15);

        // ==========================================
        // 4. BUSCAR HORARIOS
        // ==========================================

        const horarios = new Map();

        for (const elemento of document.querySelectorAll('*')) {

            if (elemento.children.length > 0) continue;

            const texto = (elemento.innerText || elemento.textContent || '').trim();

            if (
                /\\b\\d{1,2}:\\d{2}\\b/.test(texto) &&
                texto.length < 30
            ) {

                const selector = obtenerSelector(elemento);

                if (selector.classes.length > 0) {
                    horarios.set(
                        selector.selector,
                        selector
                    );
                }
            }
        }

        resultado.horarios = [
            ...horarios.values()
        ].slice(0, 15);

        // ==========================================
        // 5. BUSCAR MENU DE MERCADOS
        // ==========================================

        const botones = [
            ...document.querySelectorAll('button')
        ];

        const botonDoble = botones.find(b =>
            b.innerText.trim().toLowerCase() ===
            'doble oportunidad'
        );

        if (botonDoble) {

            const nav = botonDoble.closest('nav');

            if (nav) {

                resultado.menus.push({
                    ...obtenerSelector(nav),
                    tier: nav.getAttribute('data-tier'),
                    botones: nav.querySelectorAll('button').length
                });
            }

            resultado.botonDoble =
                obtenerSelector(botonDoble);

        } else {

            resultado.botonDoble = null;
        }

        return resultado;
    }
    """)


# ==========================================================
# VALIDAR SELECTORES ACTUALES
# ==========================================================

def validar_selectores(pagina):

    print("\n[VALIDACION DE SELECTORES ANTERIORES]")

    for nombre, selector in SELECTORES_ANTERIORES.items():

        try:

            cantidad = pagina.locator(selector).count()

            estado = "OK" if cantidad > 0 else "NO ENCONTRADO"

            print(
                f"{nombre:<30} {estado:<15} "
                f"Elementos: {cantidad}"
            )

        except Exception as error:

            print(f"{nombre}: ERROR - {error}")


# ==========================================================
# MOSTRAR CANDIDATOS
# ==========================================================

def mostrar_candidatos(datos):

    titulo("CANDIDATOS DE PARTIDOS")

    for item in datos["partidos"][:10]:

        print(
            f"{item['selector']:<45} "
            f"Coincidencias: {item['cantidad']:<5} "
            f"Cuotas internas: {item['cuotas']}"
        )

    titulo("CANDIDATOS DE FECHAS")

    for item in datos["fechas"][:10]:

        print(item["selector"])

    titulo("CANDIDATOS DE EQUIPOS")

    for item in datos["equipos"][:10]:

        print(
            f"{item['selector']:<40} "
            f"Cantidad: {item['cantidad']:<5} "
            f"Ejemplos: {item['ejemplos']}"
        )

    titulo("CANDIDATOS DE HORARIOS")

    for item in datos["horarios"][:10]:

        print(item["selector"])

    titulo("MENU DE MERCADOS")

    if datos["menus"]:

        for menu in datos["menus"]:

            print("Selector:", menu["selector"])
            print("Tier:", menu["tier"])
            print("Botones:", menu["botones"])

    else:

        print("No se encontró el menú.")

    if datos["botonDoble"]:

        print(
            "Botón Doble oportunidad:",
            datos["botonDoble"]["selector"]
        )

    else:

        print("No se encontró Doble oportunidad.")


# ==========================================================
# GENERAR VARIABLES PARA COPIAR
# ==========================================================


def generar_variables(datos):

    print("\n" + "=" * 60)
    print("SELECTORES HTML - COPIAR Y REEMPLAZAR")
    print("=" * 60)

    selectores = {
        "SELECTOR_PARTIDO": datos["partidos"][0]["selector"] if datos["partidos"] else SELECTORES_ANTERIORES["SELECTOR_PARTIDO"],
        "SELECTOR_FECHA": datos["fechas"][0]["selector"] if datos["fechas"] else SELECTORES_ANTERIORES["SELECTOR_FECHA"],
        "SELECTOR_EQUIPOS": next(
            (x["selector"] for x in datos["equipos"]
             if "Boca Juniors" in x.get("ejemplos", [])),
            SELECTORES_ANTERIORES["SELECTOR_EQUIPOS"]
        ),
        "SELECTOR_CUOTAS": "[data-content]",
        "SELECTOR_HORARIO": datos["horarios"][0]["selector"] if datos["horarios"] else SELECTORES_ANTERIORES["SELECTOR_HORARIO"]
    }

    print("\n# SELECTORES HTML\n")

    for nombre, selector in selectores.items():
        print(f'{nombre} = "{selector}"')

    print(
        '\nTEXTO_DOBLE_OPORTUNIDAD = "Doble oportunidad"'
    )

    print("\n" + "=" * 60)


# ==========================================================
# PROGRAMA PRINCIPAL
# ==========================================================

def main():

    tiempo_inicio = time.monotonic()

    titulo("BET365 - DIAGNOSTICO DE SELECTORES HTML")

    with sync_playwright() as p:

        argumentos = {
            "headless": False,
            "args": [
                "--disable-blink-features=AutomationControlled"
            ]
        }

        if BRAVE:
            argumentos["executable_path"] = BRAVE

        navegador = p.chromium.launch(**argumentos)

        contexto = navegador.new_context(
            viewport={
                "width": 1366,
                "height": 768
            }
        )

        pagina = contexto.new_page()

        try:

            print("\n[1] Abriendo Bet365...")

            pagina.goto(
                URL_BET365,
                wait_until="domcontentloaded",
                timeout=60000
            )

            pagina.wait_for_timeout(TIEMPO_CARGA)

            print("\n[2] Cargando partidos...")

            cantidad_anterior = 0
            sin_cambios = 0

            for _ in range(MAX_SCROLLS):

                pagina.evaluate("""
                    window.scrollTo(
                        0,
                        document.body.scrollHeight
                    );
                """)

                pagina.wait_for_timeout(400)

                cantidad = pagina.locator(
                    "[data-content]"
                ).count()

                if cantidad == cantidad_anterior:
                    sin_cambios += 1
                else:
                    sin_cambios = 0

                cantidad_anterior = cantidad

                if sin_cambios >= 4:
                    break

            pagina.evaluate("window.scrollTo(0, 0)")

            pagina.wait_for_timeout(500)

            print("\n[3] Validando selectores actuales...")

            validar_selectores(pagina)

            print("\n[4] Analizando HTML...")

            datos = analizar_html(pagina)

           

            generar_variables(datos)

            # Guardar diagnóstico completo.

            selectores = {
                "SELECTOR_PARTIDO": datos["partidos"][0]["selector"].replace("div.", ".") if datos["partidos"] else ".rrc-479",
                "SELECTOR_FECHA": ".rrc-4719",
                "SELECTOR_EQUIPOS": ".ycl-4e3329",
                "SELECTOR_CUOTAS": "[data-content]",
                "SELECTOR_HORARIO": ".ycl-0eff40",
                "SELECTOR_MENU_MERCADOS": 'nav.rct-c5c7e0[data-tier="3"]',
                "SELECTOR_BOTONES_MERCADO": "button.rct-351fa8",
                "TEXTO_DOBLE_OPORTUNIDAD": "Doble oportunidad"
            }

            ruta_salida = Path("./selectores_bet365.json")

            with ruta_salida.open("w", encoding="utf-8") as archivo:
                json.dump(selectores, archivo, indent=4, ensure_ascii=False)

            tiempo_total = time.monotonic() - tiempo_inicio

            titulo("DIAGNOSTICO TERMINADO")

            print(
                "[OK] Informe guardado:",
                ruta_salida.resolve()
            )

            print(
                f"[TIEMPO] {tiempo_total:.2f} segundos"
            )

            print(
                "\nRevisa los candidatos antes de "
                "reemplazar los selectores."
            )

        finally:

            navegador.close()


if __name__ == "__main__":

    try:
        main()

    except KeyboardInterrupt:

        print("\nDiagnóstico interrumpido.")

    except Exception as error:

        print("\n[ERROR]", error)

        raise

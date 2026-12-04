import os
import re
import json
import time
import unicodedata
from pathlib import Path
from playwright.sync_api import sync_playwright


ARCHIVO_TRIGGER = Path("./data/bet365_trigger.txt")
ARCHIVO_DONE = Path("./data/bet365_done.txt")

# ==========================================================
# CONFIGURACION
# ==========================================================

URL_RESULTADO_PARTIDO = (
    "https://www.bet365.pe/#/AC/B1/C1/D1002/G40/J99/Q1/F%5E2001/"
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

ARCHIVO_JSON_SALIDA = Path("./data/bet365.json")


TIEMPO_CARGA = 5
MAX_SCROLLS = 30

HEADLESS = False
PERFIL_BET365 = Path("./perfil_bet365")

# ==========================================================
# SELECTORES HTML
# ==========================================================

SELECTOR_PARTIDO = ".rgl-542d6e"
SELECTOR_FECHA = ".rrc-4719"
SELECTOR_EQUIPOS = ".ycl-4e3329"
SELECTOR_CUOTAS = "[data-content]"
SELECTOR_HORARIO = ".ycl-0eff40"

# --- DESHABILITADO TEMPORALMENTE (DOBLE OPORTUNIDAD) ---
 # Menú de mercados
SELECTOR_MENU_MERCADOS = 'nav.rct-c5c7e0[data-tier="3"]'

 # Botón de mercado
SELECTOR_BOTONES_MERCADO = "button.rct-351fa8"

TEXTOS_DOBLE_OPORTUNIDAD = [
     "Doble oportunidad",
     "Double chance",
 ]
# -------------------------------------------------------

EQUIVALENCIAS_EQUIPOS = {
    "nottm": "nottingham",
    "utd": "united",
    "ath": "atletico",
}


# ==========================================================
# UTILIDADES
# ==========================================================

def normalizar_texto(texto):

    texto = str(texto or "").strip().lower()

    texto = unicodedata.normalize("NFD", texto)

    texto = "".join(
        c for c in texto
        if unicodedata.category(c) != "Mn"
    )

    return re.sub(r"\s+", " ", texto)


def convertir_cuota(valor):

    if not valor:
        return None

    valor = str(valor).strip()

    try:

        if "/" in valor:

            numerador, denominador = valor.split("/", 1)

            resultado = (
                float(numerador) / float(denominador)
            ) + 1

        else:

            resultado = float(valor)

        return round(resultado, 3)

    except (ValueError, ZeroDivisionError):

        return None


def normalizar_equipo(texto):

    base = normalizar_texto(texto)
    base = re.sub(r"\b(de|del|la|las|los|el|fc|cf|cd|ca)\b", " ", base)
    palabras = [
        EQUIVALENCIAS_EQUIPOS.get(p, p)
        for p in base.split()
    ]
    return " ".join(palabras).strip()


def crear_clave_partido(partido):

    return (
        normalizar_equipo(partido.get("local")),
        normalizar_equipo(partido.get("visitante")),
        normalizar_texto(partido.get("fecha")),
        normalizar_texto(partido.get("horario"))
    )


# ==========================================================
# EXTRACCION DEL HTML
# ==========================================================

def extraer_partidos_html(pagina):

    """
    Extrae los partidos directamente del DOM.
    Utiliza exclusivamente los selectores globales.
    """

    return pagina.evaluate("""
    (selectores) => {

        const resultado = [];

        const elementos = document.querySelectorAll(
            selectores.SELECTOR_FECHA + ', ' +
            selectores.SELECTOR_PARTIDO
        );

        let fechaActual = '';

        for (const elemento of elementos) {

            // Detectar encabezado de fecha

            if (elemento.matches(selectores.SELECTOR_FECHA)) {

                const fecha = elemento.querySelector(
                    '.ccu-a42f35'
                );

                if (fecha) {
                    fechaActual = fecha.innerText.trim();
                }

                continue;
            }

            // Detectar partido

            if (!elemento.matches(selectores.SELECTOR_PARTIDO)) {
                continue;
            }

            const equipos = [
                ...elemento.querySelectorAll(
                    selectores.SELECTOR_EQUIPOS
                )
            ].map(e => e.innerText.trim());

            if (equipos.length < 2) {
                continue;
            }

            const cuotas = [
                ...elemento.querySelectorAll(
                    selectores.SELECTOR_CUOTAS
                )
            ].map(e => e.getAttribute('data-content'));

            const horarioElemento = elemento.querySelector(
                selectores.SELECTOR_HORARIO
            );

            const horario = horarioElemento
                ? horarioElemento.innerText.trim()
                : '';

            // Intentar localizar FI en el DOM

            let fi = '';

            let contenedor = elemento;

            for (let nivel = 0; nivel < 7; nivel++) {

                if (!contenedor) break;

                const atributos = [
                    'data-fi',
                    'data-event-id',
                    'data-eventid',
                    'data-id'
                ];

                for (const atributo of atributos) {

                    const valor = contenedor.getAttribute(
                        atributo
                    );

                    if (valor && /^\\d+$/.test(valor)) {
                        fi = valor;
                        break;
                    }
                }

                if (fi) break;

                const html = contenedor.outerHTML || '';

                const patrones = [
                    /data-fi=["'](\\d+)["']/i,
                    /data-event-id=["'](\\d+)["']/i,
                    /\\/E(\\d+)\\//i,
                    /[?&]FI=(\\d+)/i,
                    /FI=(\\d+)/i
                ];

                for (const patron of patrones) {

                    const coincidencia = html.match(patron);

                    if (coincidencia) {
                        fi = coincidencia[1];
                        break;
                    }
                }

                if (fi) break;

                contenedor = contenedor.parentElement;
            }

            resultado.push({

                FI: fi,

                local: equipos[0],

                visitante: equipos[1],

                partido: equipos[0] + ' v ' + equipos[1],

                fecha: fechaActual,

                horario: horario,

                cuotas: cuotas

            });
        }

        return resultado;
    }
    """, {
        "SELECTOR_PARTIDO": SELECTOR_PARTIDO,
        "SELECTOR_FECHA": SELECTOR_FECHA,
        "SELECTOR_EQUIPOS": SELECTOR_EQUIPOS,
        "SELECTOR_CUOTAS": SELECTOR_CUOTAS,
        "SELECTOR_HORARIO": SELECTOR_HORARIO
    })


# ==========================================================
# CARGAR TODOS LOS PARTIDOS
# ==========================================================

def cargar_todos_los_partidos(pagina):

    """
    Realiza desplazamientos para permitir que Bet365
    cargue los partidos que estén fuera de pantalla.
    """

    partidos_anteriores = 0

    intentos_sin_cambios = 0

    for intento in range(MAX_SCROLLS):

        pagina.evaluate("""
            window.scrollTo(
                0,
                document.body.scrollHeight
            );
        """)

        pagina.wait_for_timeout(400)

        cantidad = pagina.locator(
            SELECTOR_PARTIDO
        ).count()

        if cantidad == partidos_anteriores:

            intentos_sin_cambios += 1

        else:

            intentos_sin_cambios = 0

        partidos_anteriores = cantidad

        if intentos_sin_cambios >= 4:
            break

    pagina.evaluate("window.scrollTo(0, 0)")

    pagina.wait_for_timeout(500)

    return extraer_partidos_html(pagina)


# ==========================================================
# PREPARAR RESULTADO DEL PARTIDO
# ==========================================================

def preparar_resultado_partido(partido):

    cuotas = partido.get("cuotas", [])

    cuota_local = (
        convertir_cuota(cuotas[0])
        if len(cuotas) > 0 else None
    )

    cuota_empate = (
        convertir_cuota(cuotas[1])
        if len(cuotas) > 1 else None
    )

    cuota_visitante = (
        convertir_cuota(cuotas[2])
        if len(cuotas) > 2 else None
    )

    disponible = any([
        cuota_local is not None,
        cuota_empate is not None,
        cuota_visitante is not None
    ])

    return {

        "FI": partido.get("FI", ""),

        "partido": partido.get("partido", ""),

        "local": partido.get("local", ""),

        "visitante": partido.get("visitante", ""),

        "fecha": partido.get("fecha", ""),

        "resultado_partido": {

            "cuota_local": cuota_local,

            "cuota_empate": cuota_empate,

            "cuota_visitante": cuota_visitante,

            "estado": (
                "Disponible" if disponible
                else "No disponible"
            )
        },

        "doble_oportunidad": [],

        "_horario": partido.get("horario", "")
    }


# ==========================================================
# NAVEGAR A DOBLE OPORTUNIDAD (DESHABILITADO TEMPORALMENTE)
# ==========================================================
def abrir_doble_oportunidad(pagina):

     print("\n[3] Cambiando a Doble oportunidad...")

     menu = pagina.locator(SELECTOR_MENU_MERCADOS)

     menu.wait_for(
         state="visible",
         timeout=15000
     )

     pagina.wait_for_timeout(200)

     botones = menu.locator(
         SELECTOR_BOTONES_MERCADO
     )

     objetivos_norm = [
         normalizar_texto(etiqueta)
         for etiqueta in TEXTOS_DOBLE_OPORTUNIDAD
     ]

     boton_visible = None

     for i in range(botones.count()):

         candidato = botones.nth(i)
         texto = candidato.inner_text().strip()
         texto_norm = normalizar_texto(texto)
         lineas_norm = [
             normalizar_texto(linea)
             for linea in texto.splitlines()
             if linea.strip()
         ]

         coincide = any(
             obj in lineas_norm or texto_norm == obj
             for obj in objetivos_norm
         )

         if coincide and candidato.is_visible():
             boton_visible = candidato
             break

     if boton_visible is None:

         raise RuntimeError(
             f"No se encontró la pestaña para {TEXTOS_DOBLE_OPORTUNIDAD}."
         )

     cuotas_antes = pagina.evaluate(
         """
         ({ selectorPartido, selectorCuotas }) => {
             const primero = document.querySelector(selectorPartido);
             if (!primero) return [];
             return [...primero.querySelectorAll(selectorCuotas)]
                 .map(el => (el.getAttribute('data-content') || '').trim());
         }
         """,
         {
             "selectorPartido": SELECTOR_PARTIDO,
             "selectorCuotas": SELECTOR_CUOTAS,
         },
     )

     boton_visible.click()

     if not cuotas_antes:
         pagina.wait_for_timeout(800)
         return

     for _ in range(15):
         pagina.wait_for_timeout(200)

         cuotas_cambiaron = pagina.evaluate(
             """
             ({ selectorPartido, selectorCuotas, cuotasPrevias }) => {
                 const primero = document.querySelector(selectorPartido);
                 if (!primero) return false;
                 const cuotasActuales = [...primero.querySelectorAll(selectorCuotas)]
                     .map(el => (el.getAttribute('data-content') || '').trim());
                 return (
                     cuotasActuales.length > 0 &&
                     JSON.stringify(cuotasActuales) !== JSON.stringify(cuotasPrevias)
                 );
             }
             """,
             {
                 "selectorPartido": SELECTOR_PARTIDO,
                 "selectorCuotas": SELECTOR_CUOTAS,
                 "cuotasPrevias": cuotas_antes,
             },
         )

         if cuotas_cambiaron:
             pagina.wait_for_timeout(300)
             break


def preparar_doble_oportunidad(partido):

     cuotas = partido.get("cuotas", [])

     selecciones = [

         {
             "etiqueta": "1X",

             "seleccion": (
                 partido.get("local", "") + " o Empate"
             )
         },

         {
             "etiqueta": "X2",

             "seleccion": (
                 "Empate o " + partido.get("visitante", "")
             )
         },

         {
             "etiqueta": "12",

             "seleccion": (
                 partido.get("local", "") + " o "
                 + partido.get("visitante", "")
             )
         }
     ]

     resultado = []

     for indice, seleccion in enumerate(selecciones):

         cuota = (
             convertir_cuota(cuotas[indice])
             if indice < len(cuotas)
             else None
         )

         if cuota is None:
             continue

         resultado.append({

             "seleccion": seleccion["seleccion"],

             "etiqueta": seleccion["etiqueta"],

             "cuota_decimal": cuota,

             "estado": "Disponible"

         })

     return resultado

 #==========================================================
 #RELACIONAR LOS DOS MERCADOS
 #==========================================================

def unificar_mercados(
    partidos_resultado,
    partidos_doble=None
):

    print("\n[3] Preparando mercado Resultado del partido...")

    resultado_final = {}

    for partido in partidos_resultado:

        datos = preparar_resultado_partido(partido)
        clave = crear_clave_partido(partido)
        identificador = (
            "FI_" + datos["FI"]
            if datos["FI"]
            else "PARTIDO_" + "|".join(clave)
        )
        resultado_final[identificador] = datos

    #--- DESHABILITADO TEMPORALMENTE (CRUCE CON DOBLE OPORTUNIDAD) ---
    indice_partidos = {}
    
    for identificador, datos in resultado_final.items():
    
        clave = crear_clave_partido({
            "local": datos["local"],
            "visitante": datos["visitante"],
            "fecha": datos["fecha"],
            "horario": datos["_horario"]
        })
        indice_partidos[clave] = identificador
    
    encontrados = 0
    
    for partido in (partidos_doble or []):
    
        clave = crear_clave_partido(partido)
        identificador = indice_partidos.get(clave)
    
        if identificador is None:
    
            clave_reducida = clave[:3]
            coincidencias = [
                id_existente
                for clave_existente, id_existente in indice_partidos.items()
                if clave_existente[:3] == clave_reducida
            ]
    
            if len(coincidencias) == 1:
                identificador = coincidencias[0]
    
        if identificador is None:
    
            nuevo_id = (
                "FI_" + partido.get("FI", "")
                if partido.get("FI")
                else "PARTIDO_DOBLE_" + "|".join(clave)
            )
    
            resultado_final[nuevo_id] = {
                "FI": partido.get("FI", ""),
                "partido": partido.get(
                    "partido",
                    f"{partido.get('local', '')} v {partido.get('visitante', '')}".strip()
                ),
                "local": partido.get("local", ""),
                "visitante": partido.get("visitante", ""),
                "fecha": partido.get("fecha", ""),
                "resultado_partido": {
                    "cuota_local": None,
                    "cuota_empate": None,
                    "cuota_visitante": None,
                    "estado": "No disponible"
                },
                "doble_oportunidad": preparar_doble_oportunidad(partido),
                "_horario": partido.get("horario", "")
            }
    
            if resultado_final[nuevo_id]["doble_oportunidad"]:
                encontrados += 1
    
            continue
    
        resultado_final[identificador][
            "doble_oportunidad"
        ] = preparar_doble_oportunidad(partido)
    
        if resultado_final[identificador]["doble_oportunidad"]:
            encontrados += 1
    # -----------------------------------------------------------------

    partidos = list(resultado_final.values())

    for partido in partidos:
        partido.pop("_horario", None)

    print(f"[OK] Partidos encontrados: {len(partidos)}")
    print(f"[OK] Partidos con doble oportunidad: {encontrados}")
    print(f"[INFO] Sin doble oportunidad: {len(partidos) - encontrados}")
    print("[DEBUG HULL DOBLE]", [p for p in partidos_doble if "hull" in normalizar_texto(p.get("local"))])

    return partidos


# ==========================================================
# GUARDAR JSON
# ==========================================================

def guardar_json(datos):
    ARCHIVO_JSON_SALIDA.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    with ARCHIVO_JSON_SALIDA.open(
        "w",
        encoding="utf-8"
    ) as archivo:
        json.dump(
            datos,
            archivo,
            indent=4,
            ensure_ascii=False
        )

    print(
        "[ARCHIVO]",
        ARCHIVO_JSON_SALIDA.resolve()
    )


def main():

    print("=" * 65)
    print("BET365 - SCRAPER HTML")
    print("RESULTADO DEL PARTIDO")
    print("RESULTADO DEL PARTIDO + DOBLE OPORTUNIDAD")
    print("=" * 65)

    tiempo_inicio = time.monotonic()

    partidos_resultado = []
    partidos_doble_oportunidad = []
    partidos_json_final = []
    PERFIL_BET365.mkdir(parents=True, exist_ok=True)

    ARCHIVO_TRIGGER.parent.mkdir(parents=True, exist_ok=True)
    if ARCHIVO_TRIGGER.exists():
        ARCHIVO_TRIGGER.unlink(missing_ok=True)
    if ARCHIVO_DONE.exists():
        ARCHIVO_DONE.unlink(missing_ok=True)

    with sync_playwright() as p:

        # Primera apertura visible para login manual
        args_contexto = {
            "user_data_dir": str(PERFIL_BET365.resolve()),
            "headless": HEADLESS,
            "viewport": {
                "width": 1366,
                "height": 768
            },
            "args": [
                "--disable-blink-features=AutomationControlled",
            ]
        }

        if BRAVE:
            args_contexto["executable_path"] = BRAVE

        contexto = p.chromium.launch_persistent_context(**args_contexto)
        pagina = contexto.pages[0] if contexto.pages else contexto.new_page()
        for extra in contexto.pages[1:]:
            try:
                extra.close()
            except Exception:
                pass

        cdp = contexto.new_cdp_session(pagina)
        ventana_info = cdp.send("Browser.getWindowForTarget")
        window_id = ventana_info["windowId"]

        def ocultar_ventana():
            try:
                cdp.send("Browser.setWindowBounds", {
                    "windowId": window_id,
                    "bounds": {
                        "left": -2400,
                        "top": -2400,
                        "width": 1366,
                        "height": 768,
                        "windowState": "normal"
                    }
                })
            except Exception as e:
                print(f"[AVISO] No se pudo mover la ventana: {e}")

        def ejecutar_ciclo_extraccion(es_primera_vez: bool):
            nonlocal partidos_resultado, partidos_doble_oportunidad, partidos_json_final

            if es_primera_vez:
                print("\n[1] Abriendo Bet365 para inicio de sesión...")
                pagina.goto(
                    URL_RESULTADO_PARTIDO,
                    wait_until="domcontentloaded",
                    timeout=60000
                )
                pagina.locator(SELECTOR_PARTIDO).first.wait_for(
                    state="visible",
                    timeout=15000
                )
                pagina.wait_for_timeout(600)

                print("\n[LOGIN MANUAL]")
                print("1. Inicia sesión en Bet365 si lo necesitas.")
                print("2. Vuelve aquí y presiona ENTER para ocultar la ventana y extraer...")
                input()

                ocultar_ventana()
                pagina.wait_for_timeout(400)
            else:
                print("\n[1] Refrescando Bet365 en sesión activa...")
                pagina.evaluate("window.scrollTo(0, 0)")
                pagina.reload(
                    wait_until="domcontentloaded",
                    timeout=60000
                )
                # Si al recargar cayó en otra ruta hash y no en la URL objetivo, navegamos
                if URL_RESULTADO_PARTIDO.split("#")[-1] not in pagina.url:
                    pagina.goto(
                        URL_RESULTADO_PARTIDO,
                        wait_until="domcontentloaded",
                        timeout=60000
                    )
                pagina.locator(SELECTOR_PARTIDO).first.wait_for(
                    state="visible",
                    timeout=20000
                )
                pagina.wait_for_timeout(1000)

            texto_body = pagina.locator("body").inner_text()
            hay_login = any(
                p in texto_body.lower()
                for p in ["iniciar sesión", "iniciar sesion", "log in", "registrarse", "join"]
            )
            tiene_moneda = any(m in texto_body for m in ["S/", "$", "€"])

            if tiene_moneda and not hay_login:
                print("[SESION] Probablemente iniciada (se detecta moneda/saldo y sin botón de login)")
            elif hay_login:
                print("[SESION] NO iniciada (se ve opción de login/registro)")
            else:
                print("[SESION] Dudosa")

            print("\n[2] Extrayendo resultado del partido...")
            partidos_resultado = extraer_partidos_html(pagina)
            print(f"[OK] Partidos encontrados: {len(partidos_resultado)}")
            abrir_doble_oportunidad(pagina)

            print("\n[4] Extrayendo doble oportunidad...")
            partidos_doble_oportunidad = extraer_partidos_html(pagina)
            print(f"[OK] Partidos con doble oportunidad extraídos: {len(partidos_doble_oportunidad)}")

            partidos_json_final = unificar_mercados(partidos_resultado, partidos_doble_oportunidad)

            print("\n[4] Guardando archivo JSON...")
            guardar_json(partidos_json_final)

            ARCHIVO_DONE.write_text("done\n", encoding="utf-8")
            print("[RESIDENTE] Ciclo listo. Esperando siguiente señal...")

        try:
            # Primera ejecución inmediata al arrancar
            ejecutar_ciclo_extraccion(es_primera_vez=True)

            # Bucle en espera con bajo consumo de CPU hasta que main.py pida otro ciclo
            while True:
                if ARCHIVO_TRIGGER.exists():
                    try:
                        ARCHIVO_TRIGGER.unlink(missing_ok=True)
                    except Exception:
                        pass

                    if ARCHIVO_DONE.exists():
                        try:
                            ARCHIVO_DONE.unlink(missing_ok=True)
                        except Exception:
                            pass

                    ejecutar_ciclo_extraccion(es_primera_vez=False)

                time.sleep(1)

        finally:
            try:
                contexto.close()
            except Exception:
                pass


# ==================================================
# PUNTO DE ENTRADA
# ==================================================

if __name__ == "__main__":

    try:
        main()

    except KeyboardInterrupt:
        print("\n[AVISO] Proceso interrumpido.")

    except Exception as error:
        print("\n[ERROR GENERAL]", error)
        raise
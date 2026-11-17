import os
import re
import json
import time
from pathlib import Path
from urllib.parse import unquote
from playwright.sync_api import sync_playwright

# ==================================================
# CONFIGURACION
# ==================================================

URL_UPCOMING = (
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

ARCHIVO_JSON_SALIDA = Path("./data/bet365.json")

TIEMPO_UPCOMING = 20
TIEMPO_DETALLE = 15
TIEMPO_REINTENTO = 2
TIMEOUT_RECARGA = 60000
TIEMPO_UPCOMING = 20
MERCADOS_OBJETIVO = {
    "40": "Resultado del partido",
    "10114": "Doble oportunidad"
}


# ==================================================
# EXPRESIONES REGULARES PRECOMPILADAS
# ==================================================
REGEX_CAMPOS = re.compile(r"(?:^|;)([A-Z0-9]+)=([^;|]*)")


# ==================================================
# VARIABLES DE CAPTURA
# ==================================================

contenido_upcoming = None
contenidos_upcoming = []

fi_actual = None
contenido_detalle = None
url_detalle = None
respuestas_upcoming_eventos = []
competicion_en_proceso = None

nombres_competiciones_por_id = {}

partidos_por_competicion = {}


def escuchar_solicitudes(request):

    global competicion_en_proceso
    global nombres_competiciones_por_id

    url = request.url

    if "matchmarketscontentapi/soccerupcomingmatches" not in url:
        return

    url_decodificada = unquote(url)
    coincidencia = re.search(r"#E(\d+)#", url_decodificada)

    id_competicion = (
        coincidencia.group(1) if coincidencia else "GENERAL"
    )

    if id_competicion != "GENERAL" and competicion_en_proceso:
        nombres_competiciones_por_id[id_competicion] = competicion_en_proceso

    print("\n[REQUEST UPCOMING]")
    print(f"Competición: {competicion_en_proceso or 'GENERAL'}")
    print(f"ID: {id_competicion}")
    print("Método:", request.method)
# ==================================================
# ESCUCHAR RESPUESTAS DE BET365
# ==================================================



def escuchar_respuestas(response):

    global contenido_upcoming
    global contenidos_upcoming
    global contenido_detalle
    global url_detalle  
    global respuestas_upcoming_eventos

    url = response.url

    # UPCOMING DE COMPETICIONES
    if "matchmarketscontentapi/soccerupcomingmatches" in url:

        url_decodificada = unquote(url)
        coincidencia = re.search(r"#E(\d+)#", url_decodificada)
        id_competicion = coincidencia.group(1) if coincidencia else "GENERAL"

        contenido = ""

        try:
            if response.status == 200:
                contenido = response.text()
        except Exception as error:
            print("[ERROR LEYENDO UPCOMING]", repr(error))

        respuestas_upcoming_eventos.append({
            "id": id_competicion,
            "status": response.status,
            "contenido": contenido,
            "url": url
        })

        cantidad = len(contenido)
        partidos = extraer_partidos(contenido) if contenido else []

        print(
            f"[UPCOMING] ID={id_competicion} | "
            f"HTTP={response.status} | "
            f"{cantidad:,} caracteres | "
            f"{len(partidos)} eventos"
        )

        # Guardar partidos asociados a su competición
        if (
            id_competicion != "GENERAL"
            and response.status == 200
            and partidos
        ):

            if id_competicion not in partidos_por_competicion:
                partidos_por_competicion[id_competicion] = {}

            for partido in partidos:
                partidos_por_competicion[id_competicion][partido["FI"]] = partido

        if response.status == 200 and cantidad > 100:

            contenido_upcoming = contenido

            if contenido not in contenidos_upcoming:
                contenidos_upcoming.append(contenido)

        return

    # DETALLE DEL PARTIDO
    if response.status != 200:
        return

    if "matchbettingcontentapi/coupon" in url:

        if not fi_actual:
            return

        url_decodificada = unquote(url)

        if f"E{fi_actual}#" not in url_decodificada:
            return

        try:
            contenido = response.text()

            if contenido:
                contenido_detalle = contenido
                url_detalle = url

                print(
                    f"[DETALLE] FI={fi_actual} | "
                    f"{len(contenido):,} caracteres"
                )

        except Exception as error:
            print("[ERROR DETALLE]", repr(error))


# ==================================================
# ESPERAR RESPUESTA (POLLING ADAPTATIVO)
# ==================================================


def esperar_respuesta(pagina, tipo, timeout=5):

    global contenido_upcoming
    global contenido_detalle

    inicio = time.monotonic()

    while time.monotonic() - inicio < timeout:

        if tipo == "upcoming":
            if contenido_upcoming and len(contenido_upcoming) > 1000:
                return True

        elif tipo == "detalle":
            if contenido_detalle and len(contenido_detalle) > 1000:
                if "|EV;" in contenido_detalle and "|MG;" in contenido_detalle:
                    return True

        pagina.wait_for_timeout(100)

    return False


def esperar_nuevo_upcoming(pagina, cantidad_anterior, timeout=3.0):

    inicio = time.monotonic()
    intervalo = 0.05

    while time.monotonic() - inicio < timeout:
        if len(contenidos_upcoming) > cantidad_anterior:
            return True
        pagina.wait_for_timeout(int(intervalo * 1000))
        if intervalo < 0.2:
            intervalo += 0.02

    return False


# ==================================================
# DETECTAR Y DESPLEGAR COMPETICIONES
# ==================================================


def esperar_competiciones(pagina, timeout=30):

    print("[ESPERA] Buscando encabezados de competiciones...")

    inicio = time.monotonic()

    while time.monotonic() - inicio < timeout:

        try:

            cantidad = pagina.locator(".rrc-5f8").count()

            if cantidad > 0:

                print(
                    f"[OK] DOM preparado. "
                    f"{cantidad} competiciones detectadas."
                )

                return True

        except Exception:
            pass

        pagina.wait_for_timeout(300)

    print("[ERROR] No aparecieron los encabezados de competiciones.")

    return False


def imprimir_resumen_competiciones():

    print("\n" + "=" * 75)
    print("INFORME FINAL: PARTIDOS POR COMPETICION")
    print("=" * 75)

    total_partidos = 0

    for id_competicion, partidos_dict in partidos_por_competicion.items():

        nombre = nombres_competiciones_por_id.get(
            id_competicion,
            "Competición desconocida"
        )

        partidos = list(partidos_dict.values())

        print(f"\nCOMPETICION: {nombre}")
        print(f"ID: {id_competicion}")
        print(f"Partidos recuperados: {len(partidos)}")
        print("-" * 65)

        for partido in partidos:

            print(
                f"FI: {partido['FI']} | "
                f"{partido['Partido']}"
            )

        total_partidos += len(partidos)

    print("\n" + "=" * 75)
    print(f"COMPETICIONES CON PARTIDOS: {len(partidos_por_competicion)}")
    print(f"TOTAL DE PARTIDOS RECUPERADOS: {total_partidos}")
    print("=" * 75)


def desplegar_competiciones(pagina):

    print("\n" + "=" * 65)
    print("DESPLIEGUE AUTOMATICO DE COMPETICIONES")
    print("=" * 65)

    if not esperar_competiciones(pagina, timeout=30):

        print("[ERROR] No se puede iniciar el despliegue.")
        return

    selector = ".rrc-5f8"

    nombres = pagina.locator(selector).evaluate_all("""
        elementos => elementos.map(el =>
            el.querySelector('.rrc-4e3')?.innerText.trim() || ''
        ).filter(Boolean)
    """)

    print(f"\nCompeticiones detectadas: {len(nombres)}")

    # Identificar las competiciones que están cerradas
    cerradas = []

    for nombre in nombres:

        estado = obtener_estado_competicion(pagina, nombre)

        if estado is None:
            print(f"[AVISO] No se pudo identificar: {nombre}")
            continue

        if not estado["abierta"]:
            cerradas.append(nombre)

    print(f"Competiciones inicialmente cerradas: {len(cerradas)}")

    abiertas = 0
    fallidas = 0

    # Recorrer exclusivamente las competiciones inicialmente cerradas
    for indice, nombre in enumerate(cerradas, 1):

        print("\n" + "-" * 65)
        print(f"[{indice}/{len(cerradas)}] COMPETICION: {nombre}")
        print("-" * 65)

        try:

            # Intentar desplegar
            exito, cantidad = abrir_competicion(
                pagina, nombre
            )

            if exito:

                print(
                    f"[OK] {nombre} | ABIERTA | "
                    f"{cantidad} partidos"
                )

                abiertas += 1

            else:

                print(f"[FALLO] {nombre}")
                fallidas += 1

                print("[RECUPERACION] Recargando Bet365...")

                if recuperar_pagina(pagina):

                    print(
                        "[RECUPERACION] Página recuperada. "
                        "Continuando con la siguiente competición."
                    )

                else:

                    print(
                        "[ERROR] No se pudo recuperar la página. "
                        "Se continuará con el siguiente intento."
                    )

            pagina.wait_for_timeout(300)

        except Exception as error:

            print(f"[ERROR GENERAL] {nombre}: {repr(error)}")

            fallidas += 1

            print("[RECUPERACION] Recargando Bet365...")

            recuperar_pagina(pagina)
            imprimir_resumen_competiciones()
    print("\n" + "=" * 65)
    print("DESPLIEGUE FINALIZADO")
    print("=" * 65)

    print(f"Competiciones detectadas: {len(nombres)}")
    print(f"Inicialmente cerradas: {len(cerradas)}")
    print(f"Abiertas correctamente: {abiertas}")
    print(f"Fallidas: {fallidas}")
    print(f"Respuestas upcoming acumuladas: {len(contenidos_upcoming)}")

    print("=" * 65)



def recuperar_pagina(pagina):

    global contenido_upcoming

    print("[RECUPERACION] Recargando Bet365...")

    contenido_upcoming = None

    try:
        pagina.reload(
            wait_until="domcontentloaded",
            timeout=TIMEOUT_RECARGA
        )

        pagina.locator(".rrc-5f8").first.wait_for(
            state="attached",
            timeout=25000
        )

        esperar_respuesta(
            pagina,
            "upcoming",
            TIEMPO_UPCOMING
        )

        pagina.wait_for_timeout(1000)

        print("[RECUPERACION] Página recuperada.")
        return True

    except Exception as error:

        print("[RECUPERACION] No se pudo recuperar:", repr(error))
        return False



def obtener_estado_competicion(pagina, nombre):

    return pagina.evaluate("""
        nombre => {
            const bloques = [...document.querySelectorAll('.rrc-5f8')];

            const bloque = bloques.find(el =>
                el.querySelector('.rrc-4e3')?.innerText.trim() === nombre
            );

            if (!bloque) return null;

            const contenido = bloque.parentElement?.nextElementSibling;

            if (!contenido) {
                return {
                    abierta: false,
                    partidos: 0
                };
            }

            const partidos = contenido.querySelectorAll('.rrc-3a').length;

            // Comprobar si el contenido está realmente visible
            const estilo = window.getComputedStyle(contenido);

            const visible =
                estilo.display !== 'none' &&
                estilo.visibility !== 'hidden' &&
                contenido.getBoundingClientRect().height > 0;

            return {
                abierta: visible && partidos > 0,
                partidos: partidos
            };
        }
    """, nombre)

def esperar_expansion(pagina, nombre, timeout=10):

    inicio = time.monotonic()

    while time.monotonic() - inicio < timeout:

        estado = obtener_estado_competicion(pagina, nombre)

        if estado and estado["abierta"]:
            return estado

        pagina.wait_for_timeout(250)

    return obtener_estado_competicion(pagina, nombre)




def esperar_respuesta_competicion(pagina, indice_anterior, timeout=15):

    inicio = time.monotonic()

    while time.monotonic() - inicio < timeout:

        if len(respuestas_upcoming_eventos) > indice_anterior:

            respuesta = respuestas_upcoming_eventos[indice_anterior]

            if respuesta["status"] != 200:
                print(
                    f"[ERROR HTTP] {respuesta['status']} | "
                    f"ID={respuesta['id']}"
                )
                return False, 0

            partidos = extraer_partidos(respuesta["contenido"])

            if partidos:
                return True, len(partidos)

            print(
                f"[RESPUESTA SIN EVENTOS] "
                f"ID={respuesta['id']}"
            )

            return False, 0

        # Importante: permite procesar eventos de Playwright
        pagina.wait_for_timeout(100)

    print("[TIMEOUT] No llegó ninguna respuesta upcoming.")

    return False, 0



def abrir_competicion(pagina, nombre):

    global respuestas_upcoming_eventos
    global competicion_en_proceso

    estado = obtener_estado_competicion(pagina, nombre)

    if estado is None:
        return False, 0

    if estado["abierta"]:
        return True, estado["partidos"]

    try:

        indice = pagina.locator(".rrc-5f8").evaluate_all("""
            (elementos, nombre) => elementos.findIndex(el =>
                el.querySelector('.rrc-4e3')?.innerText.trim() === nombre
            )
        """, nombre)

        if indice == -1:
            print("[ERROR] Competición no encontrada.")
            return False, 0

        encabezado = (
            pagina.locator(".rrc-5f8")
            .nth(indice)
            .locator(".rrc-4e3")
        )

        # Registrar respuestas antes del clic
        cantidad_anterior = len(respuestas_upcoming_eventos)

        # Identificar competición actual
        competicion_en_proceso = nombre

        print(f"[CLIC] Desplegando: {nombre}")

        encabezado.click(timeout=5000)

        # Esperar respuesta específica
        exito, cantidad = esperar_respuesta_competicion(
            pagina,
            cantidad_anterior,
            timeout=15
        )

        # Limpiar competición actual
        competicion_en_proceso = None

        if exito:

            print(
                f"[OK] {nombre} | "
                f"{cantidad} eventos recibidos"
            )

            return True, cantidad

        return False, 0

    except Exception as error:

        competicion_en_proceso = None

        print(f"[ERROR ABRIENDO {nombre}]:", repr(error))

        return False, 0


def extraer_campos(bloque):
    campos = {}

    for coincidencia in REGEX_CAMPOS.finditer(bloque):
        clave = coincidencia.group(1)
        valor = coincidencia.group(2).strip()

        # Corregir problemas de codificación UTF-8
        try:
            valor = valor.encode("latin1").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass

        campos[clave] = valor

    return campos

def extraer_partidos(texto):
    partidos = {}
    for bloque in texto.split("|"):
        bloque = bloque.strip()
        if not re.match(r"^(PA|EV);", bloque):
            continue
        datos = extraer_campos(bloque)
        fi = datos.get("FI", "").strip()
        if not fi.isdigit():
            continue
        nombre = datos.get("FD") or datos.get("EX") or datos.get("NA") or "Sin nombre"
        partidos[fi] = {
            "FI": fi,
            "Partido": nombre,
            "N2": datos.get("N2", ""),
            "N3": datos.get("N3", ""),
            "BC": datos.get("BC", "")
        }
    return list(partidos.values())


def convertir_cuota(od):
    od = str(od).strip()
    if not od:
        return None
    try:
        if "/" in od:
            numerador, denominador = od.split("/", 1)
            decimal = (float(numerador) / float(denominador)) + 1
        else:
            decimal = float(od)
        return round(decimal, 3)
    except (ValueError, ZeroDivisionError):
        return od


# ==================================================
# ANALIZAR DETALLE Y ADAPTAR A FORMATO ESTRUCTURADO
# ==================================================

def analizar_detalle(texto, fi_esperado, partido_upcoming):

    partido_info = {
        "FI": fi_esperado,
        "partido": partido_upcoming.get("Partido", ""),
        "local": "",
        "visitante": "",
        "fecha": partido_upcoming.get("BC", ""),
        "resultado_partido": {
            "cuota_local": None,
            "cuota_empate": None,
            "cuota_visitante": None,
            "estado": "No disponible"
        },
        "doble_oportunidad": []
    }

    mercado_actual = None

    for bloque in texto.split("|"):
        bloque = bloque.strip()
        if not bloque:
            continue

        tipo = bloque.split(";", 1)[0]
        datos = extraer_campos(bloque)

        if tipo == "EV":
            fi_evento = datos.get("FI", "")
            if fi_evento == fi_esperado:
                partido_info["local"] = datos.get("N2", "")
                partido_info["visitante"] = datos.get("N3", "")
                partido_info["fecha"] = datos.get("BC") or partido_info["fecha"]
                if datos.get("EX"):
                    partido_info["partido"] = datos.get("EX")
            mercado_actual = None

        elif tipo == "MG":
            mercado_id = datos.get("ID", "")
            if mercado_id in MERCADOS_OBJETIVO:
                mercado_actual = mercado_id
            else:
                mercado_actual = None

        elif tipo == "PA" and mercado_actual:
            od = datos.get("OD", "")
            cuota_dec = convertir_cuota(od)
            estado = "Suspendida" if datos.get("SU") == "1" else "Disponible"

            # Mercado 40: Resultado del Partido (1X2)
            if mercado_actual == "40":
                etiqueta = datos.get("N2", "") # 1, X, 2
                if etiqueta == "1":
                    partido_info["resultado_partido"]["cuota_local"] = cuota_dec
                    partido_info["resultado_partido"]["estado"] = estado
                elif etiqueta == "X":
                    partido_info["resultado_partido"]["cuota_empate"] = cuota_dec
                elif etiqueta == "2":
                    partido_info["resultado_partido"]["cuota_visitante"] = cuota_dec

            # Mercado 10114: Doble Oportunidad
            elif mercado_actual == "10114":
                partido_info["doble_oportunidad"].append({
                    "seleccion": datos.get("NA", ""),
                    "etiqueta": datos.get("N2", ""),
                    "cuota_decimal": cuota_dec,
                    "estado": estado
                })

    if not partido_info["partido"] and partido_info["local"] and partido_info["visitante"]:
        partido_info["partido"] = f"{partido_info['local']} v {partido_info['visitante']}"

    return partido_info


# ==================================================
# PROGRAMA PRINCIPAL
# ==================================================

def main():
    global respuestas_upcoming_eventos
    global partidos_por_competicion
    global nombres_competiciones_por_id
    global competicion_en_proceso
    global contenido_upcoming
    global contenidos_upcoming
    global contenido_detalle
    global url_detalle
    global fi_actual

    print("=" * 65)
    print("BET365 - EXTRACCION A JSON ESTRUCTURADO")
    print("=" * 65)


    respuestas_upcoming_eventos = []
    partidos_por_competicion = {}
    nombres_competiciones_por_id = {}
    competicion_en_proceso = None
    tiempo_inicio_global = time.monotonic()
    partidos_json_final = []
    partidos_fallidos = []

    with sync_playwright() as p:
        argumentos = {
            "headless": False,
            "args": ["--disable-blink-features=AutomationControlled"]
        }

        if BRAVE:
            argumentos["executable_path"] = BRAVE

        navegador = p.chromium.launch(**argumentos)
        contexto = navegador.new_context(viewport={"width": 1366, "height": 768})
        pagina = contexto.new_page()
        pagina.on("request", escuchar_solicitudes)
        pagina.on("response", escuchar_respuestas)

        try:
            print("\n[1] Abriendo Bet365...")
            contenido_upcoming = None
            contenidos_upcoming = []

            try:
                pagina.goto(URL_UPCOMING, wait_until="domcontentloaded", timeout=60000)
            except Exception as error:
                print("[AVISO]", error)

            if not esperar_respuesta(pagina, "upcoming", TIEMPO_UPCOMING):
                print("[ERROR] No se recibió respuesta upcoming.")
                return

            contenido_anterior = contenido_upcoming

            print("\n[2] Actualizando lista de partidos...")
            contenido_upcoming = None
            try:
                pagina.reload(wait_until="domcontentloaded", timeout=60000)
            except Exception as error:
                print("[AVISO]", error)

            if not esperar_respuesta(pagina, "upcoming", TIEMPO_UPCOMING):
                contenido_upcoming = contenido_anterior

            print("\n[3] Buscando competiciones...")
            desplegar_competiciones(pagina)

            print("\n" + "=" * 65)
            print("UNIFICANDO PARTIDOS")
            print("=" * 65)

            partidos_unificados = {}
            for respuesta in contenidos_upcoming:
                for partido in extraer_partidos(respuesta):
                    partidos_unificados[partido["FI"]] = partido

            if not partidos_unificados and contenido_upcoming:
                for partido in extraer_partidos(contenido_upcoming):
                    partidos_unificados[partido["FI"]] = partido

            partidos = list(partidos_unificados.values())
            total = len(partidos)
            print(f"[OK] Partidos únicos encontrados: {total}")

            if not partidos:
                print("[ERROR] No hay partidos para procesar.")
                return

            print("\n" + "=" * 65)
            print("INICIANDO RECORRIDO Y EXTRACCIÓN DE CUOTAS")
            print("=" * 65)

            for indice, partido_upcoming in enumerate(partidos, 1):
                fi = partido_upcoming["FI"]
                url_partido = f"https://www.bet365.pe/#/AC/B1/C1/D8/E{fi}/F3/I1/"

                print(f"\n[{indice}/{total}] Consultando FI: {fi} ({partido_upcoming.get('Partido')})")

                fi_actual = fi
                contenido_detalle = None
                url_detalle = None

                try:
                    pagina.goto(
                        url_partido,
                        wait_until="commit",
                        timeout=12000
                    )
                except Exception as error:
                    print("[AVISO] Navegación:", error)

                encontrado = esperar_respuesta(pagina, "detalle", timeout=TIEMPO_REINTENTO)

                if not encontrado:
                    print(f"[AVISO] FI {fi} sin respuesta a la primera. Saltando...")
                    partidos_fallidos.append({
                        "FI": fi,
                        "Partido": partido_upcoming.get("Partido", "")
                    })
                    continue

                print("[OK] Datos de cupones recibidos.")
                datos_partido = analizar_detalle(contenido_detalle, fi, partido_upcoming)
                partidos_json_final.append(datos_partido)

                # Imprimir formato solicitado en consola para validación visual rápida
                res_partido = datos_partido["resultado_partido"]
                print(f"👉 {datos_partido['partido']}")
                print(f"   RESULTADO PARTIDO -> [Local: {res_partido['cuota_local']} | Empate: {res_partido['cuota_empate']} | Visitante: {res_partido['cuota_visitante']}]")

            # Guardar archivo JSON estructurado
            with ARCHIVO_JSON_SALIDA.open("w", encoding="utf-8") as archivo:
                json.dump(partidos_json_final, archivo, indent=4, ensure_ascii=False)

            tiempo_fin_global = time.monotonic()
            tiempo_total = tiempo_fin_global - tiempo_inicio_global
            minutos = int(tiempo_total // 60)
            segundos = int(tiempo_total % 60)

            print("\nPROCESO TERMINADO")
            print("-" * 65)
            print(f"Partidos procesados correctamente: {len(partidos_json_final)}")
            print(f"Partidos fallidos: {len(partidos_fallidos)}")
            print(f"Archivo JSON generado: {ARCHIVO_JSON_SALIDA.resolve()}")
            print(f"\n⏱️ [TIEMPO TOTAL]: {minutos}m {segundos}s ({tiempo_total:.2f} segundos)")

        finally:
            fi_actual = None
            navegador.close()


if __name__ == "__main__":
    main()
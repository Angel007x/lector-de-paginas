import os
import re
import json
import time
from pathlib import Path
from urllib.parse import unquote
from playwright.sync_api import sync_playwright
from datetime import datetime, timedelta
from dotenv import load_dotenv
# ==================================================
# CONFIGURACION
# ==================================================

URL_UPCOMING = (
    "https://www.bet365.pe/#/HO/"
    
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

load_dotenv()

BET365_USER = os.getenv("BET365_USER")
BET365_PASSWORD = os.getenv("BET365_PASSWORD")
ARCHIVO_JSON_SALIDA = Path("./data/bet365.json")
PERFIL_BET365 = os.path.abspath("./perfil_bet365")
TIEMPO_UPCOMING = 3
TIEMPO_DETALLE = 1
TIEMPO_REINTENTO = 1
TIMEOUT_RECARGA = 15000
TIEMPO_LOGIN = 3
TIEMPO_COMPETICION = 1
TIEMPO_MERCADO = 1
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

 
  
 
respuestas_upcoming_eventos = []
competicion_en_proceso = None

nombres_competiciones_por_id = {}

partidos_por_competicion = {}



def diagnostico_fechas(partidos):

    from collections import Counter
    from datetime import datetime, timedelta

    hoy = datetime.now().date()
    manana = hoy + timedelta(days=1)

    fechas_esperadas = {
        hoy.strftime("%Y%m%d"),
        manana.strftime("%Y%m%d")
    }

    print("\n" + "=" * 90)
    print("DIAGNOSTICO DE FECHAS - BET365")
    print("=" * 90)

    print(f"Fecha del sistema: {datetime.now()}")
    print(f"Hoy: {hoy}")
    print(f"Mañana: {manana}")
    print(f"Total de partidos recibidos: {len(partidos)}")

    distribucion = Counter()
    problemas = []

    incluidos = 0
    excluidos = 0

    for partido in partidos:

        fi = partido.get("FI")
        nombre = partido.get("Partido")
        bc = partido.get("BC")

        bc = str(bc or "").strip()

        fecha = bc[:8] if len(bc) >= 8 else ""

        if not fecha:
            categoria = "SIN FECHA"
            problemas.append((fi, nombre, bc, categoria))

        elif not fecha.isdigit() or len(fecha) != 8:
            categoria = "FORMATO INVALIDO"
            problemas.append((fi, nombre, bc, categoria))

        elif fecha in fechas_esperadas:
            categoria = fecha
            incluidos += 1

        else:
            categoria = fecha
            excluidos += 1

        distribucion[categoria] += 1

        print(
            f"FI={fi} | "
            f"BC={repr(bc)} | "
            f"FECHA={fecha} | "
            f"{categoria} | "
            f"{nombre}"
        )

    print("\n" + "-" * 90)
    print("DISTRIBUCION DE FECHAS")
    print("-" * 90)

    for fecha, cantidad in sorted(distribucion.items()):
        print(f"{fecha}: {cantidad}")

    print("\n" + "-" * 90)
    print("RESUMEN")
    print("-" * 90)

    print(f"Total recibidos: {len(partidos)}")
    print(f"Hoy y mañana: {incluidos}")
    print(f"Otras fechas: {excluidos}")
    print(f"Sin fecha o formato inválido: {len(problemas)}")

    print("\n" + "=" * 90)
    print("PARTIDOS CON PROBLEMAS")
    print("=" * 90)

    for fi, nombre, bc, motivo in problemas:
        print(
            f"FI={fi} | "
            f"PARTIDO={nombre} | "
            f"BC={repr(bc)} | "
            f"MOTIVO={motivo}"
        )

    print("=" * 90)



def escuchar_solicitudes(request):

    global competicion_en_proceso
    global nombres_competiciones_por_id

    url = request.url

    if "homepagecontentapi/pod" not in url:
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
    global respuestas_upcoming_eventos
    global competicion_en_proceso
    global nombres_competiciones_por_id
    global partidos_por_competicion

    url = response.url

    if "homepagecontentapi/pod" not in url:
        return

    contenido = ""

    try:
        if response.status == 200:
            contenido = response.text()

    except Exception as error:
        print("[ERROR LEYENDO UPCOMING]", repr(error))

    # Extraer partidos utilizando FI
    partidos = extraer_partidos(contenido) if contenido else []

    respuestas_upcoming_eventos.append({
        "id": "GENERAL",
        "status": response.status,
        "contenido": contenido,
        "url": url
    })

    print(
        f"\n[UPCOMING] HTTP={response.status} | "
        f"{len(contenido):,} caracteres | "
        f"{len(partidos)} partidos"
    )

    # Asociar partidos con su agrupación BI
    if response.status == 200:

        for partido in partidos:

            fi = partido["FI"]
            bi = partido.get("BI", "")

            if not bi:
                continue

            if competicion_en_proceso:
                nombres_competiciones_por_id[bi] = (
                    competicion_en_proceso
                )

            if bi not in partidos_por_competicion:
                partidos_por_competicion[bi] = {}

            partidos_por_competicion[bi][fi] = partido

            print(
                f"[PARTIDO] BI={bi} | "
                f"FI={fi} | "
                f"{partido['Partido']}"
            )

    # Acumular respuestas
    if response.status == 200 and len(contenido) > 100:

        contenido_upcoming = contenido

        if contenido not in contenidos_upcoming:
            contenidos_upcoming.append(contenido)

# ==================================================
# ESPERAR RESPUESTA (POLLING ADAPTATIVO)
# ==================================================











def esperar_respuesta(pagina, tipo, timeout=5):

    global contenido_upcoming
      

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



def esperar_competiciones(pagina, timeout=5):

    print("[ESPERA] Buscando encabezados de competiciones...")

    inicio = time.monotonic()
    selector = ".rrc-39"

    while time.monotonic() - inicio < timeout:

        try:

            cantidad = pagina.locator(selector).count()

            if cantidad > 0:

                print(
                    f"[OK] {cantidad} competiciones detectadas."
                )

                return True

        except Exception as error:

            print("[AVISO] Error leyendo encabezados:", repr(error))

        pagina.wait_for_timeout(100)

    print(
        "[AVISO] Tiempo agotado buscando competiciones. "
        "Se continuará con lo que esté disponible."
    )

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

    # Esperar sin bloquear el proceso completo
    detectadas = esperar_competiciones(pagina, timeout=5)

    selector = ".rrc-39"
    nombres = []

    try:

        nombres = pagina.locator(selector).evaluate_all("""
            elementos => elementos.map(el =>
                el.querySelector('.rrc-559')?.innerText.trim() || ''
            ).filter(Boolean)
        """)

    except Exception as error:

        print("[AVISO] Error recuperando competiciones:", repr(error))

    if not nombres:

        print("[AVISO] No se pudieron recuperar nombres de competiciones.")
        print("[AVISO] Se continúa con las respuestas ya capturadas.")

        imprimir_resumen_competiciones()

        return

    print(f"\nCompeticiones detectadas: {len(nombres)}")

    # El resto de tu función continúa exactamente igual.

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

        pagina.locator(".rrc-39").first.wait_for(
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

            const bloques = [
                ...document.querySelectorAll('.rrc-5f8')
            ];

            const bloque = bloques.find(el =>
                el.querySelector('.rrc-4e3')
                    ?.innerText.trim() === nombre
            );

            if (!bloque) return null;

            // Recuperar la estructura original
            const contenido = bloque.parentElement?.nextElementSibling;

            if (!contenido) return null;

            const estilo = window.getComputedStyle(contenido);

            const visible =
                estilo.display !== 'none' &&
                estilo.visibility !== 'hidden' &&
                contenido.getBoundingClientRect().height > 0;

            const partidos = contenido.querySelectorAll(
                '.rrc-3a'
            ).length;

            return {
                abierta: visible,
                partidos: partidos
            };
        }
    """, nombre)



def diagnosticar_competicion(pagina, nombre):

    datos = pagina.evaluate("""
        nombre => {

            const bloques = [
                ...document.querySelectorAll('.rrc-5f8')
            ];

            const bloque = bloques.find(el =>
                el.querySelector('.rrc-4e3')
                    ?.innerText.trim() === nombre
            );

            if (!bloque) return null;

            const padre = bloque.parentElement;
            const siguiente = padre?.nextElementSibling;

            return {
                bloque: bloque.className,
                padre: padre?.className || null,
                siguiente: siguiente?.className || null,
                siguienteTag: siguiente?.tagName || null,
                siguienteDisplay: siguiente
                    ? getComputedStyle(siguiente).display
                    : null,
                siguienteAltura: siguiente
                    ? siguiente.getBoundingClientRect().height
                    : null
            };
        }
    """, nombre)

    print(f"[DIAGNOSTICO DOM] {nombre}: {datos}")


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

        indice = pagina.locator(".rrc-39").evaluate_all("""
            (elementos, nombre) => elementos.findIndex(el =>
                el.querySelector('.rrc-559')?.innerText.trim() === nombre
            )
        """, nombre)

        if indice == -1:
            print("[ERROR] Competición no encontrada.")
            return False, 0

        encabezado = (
            pagina.locator(".rrc-39")
            .nth(indice)
            .locator(".rrc-559")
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

    if not texto:
        return []

    for bloque in texto.split("|"):

        bloque = bloque.strip()

        if not bloque:
            continue

        tipo = bloque.split(";", 1)[0]

        # Solo procesar registros de eventos
        if tipo not in ("PA", "EV"):
            continue

        datos = extraer_campos(bloque)

        fi = datos.get("FI", "").strip()

        if not fi.isdigit():
            continue

        # Un registro de partido debe tener información
        # identificativa de un evento.
        nombre = (
            datos.get("FD")
            or datos.get("EX")
            or ""
        ).strip()

        local = datos.get("NA", "").strip()
        visitante = datos.get("N2", "").strip()

        # Evitar registros PA de cuotas y selecciones.
        if not nombre and not (local and visitante):
            continue

        if fi not in partidos:

            partidos[fi] = {
                "FI": fi,
                "Partido": "",
                "N2": "",
                "N3": "",
                "BC": ""
            }

        partido = partidos[fi]

        if nombre:
            partido["Partido"] = nombre

        elif local and visitante:
            partido["Partido"] = f"{local} v {visitante}"

        if local:
            partido["N2"] = local

        if visitante:
            partido["N3"] = visitante

        bc = datos.get("BC", "").strip()

        if re.fullmatch(r"\d{8,14}", bc):
            partido["BC"] = bc

    return list(partidos.values())



def extraer_resultado_final_html(pagina, partido_upcoming, timeout=15):

    resultado = {
        "cuota_local": None,
        "cuota_empate": None,
        "cuota_visitante": None,
        "estado": "No disponible"
    }

    nombre_partido = partido_upcoming.get("Partido", "")

    # Obtener los nombres de los equipos desde UPCOMING
    equipos = re.split(
        r"\s+v(?:s\.?)?\s+",
        nombre_partido,
        maxsplit=1,
        flags=re.IGNORECASE
    )

    if len(equipos) != 2:
        print("[HTML] No se pudieron identificar los equipos.")
        return resultado

    equipo_local = equipos[0].strip().casefold()
    equipo_visitante = equipos[1].strip().casefold()

    inicio = time.monotonic()

    try:

        encabezado = pagina.locator(".rrb-44").filter(
            has_text=re.compile(r"^Resultado final$")
        ).first

        while time.monotonic() - inicio < timeout:

            if encabezado.count() == 0:
                pagina.wait_for_timeout(200)
                continue

            if not encabezado.is_visible():
                pagina.wait_for_timeout(200)
                continue

            datos = encabezado.evaluate("""
                encabezado => {

                    const bloque = encabezado.closest('.rrb-29');

                    if (!bloque) return null;

                    return [
                        ...bloque.querySelectorAll('.rrb-89')
                    ].map(elemento => {

                        return {
                            nombre: elemento
                                .querySelector('.rrb-c5')
                                ?.innerText.trim() || '',

                            cuota: elemento
                                .querySelector('.rrb-18')
                                ?.innerText.trim() || ''
                        };

                    });
                }
            """)

            if not datos or len(datos) < 3:
                pagina.wait_for_timeout(200)
                continue

            nombre_local = datos[0]["nombre"].casefold()
            nombre_visitante = datos[2]["nombre"].casefold()

            # Comprobar que el HTML pertenece al partido actual
            if (
                equipo_local not in nombre_local
                or equipo_visitante not in nombre_visitante
            ):
                pagina.wait_for_timeout(200)
                continue

            cuotas_validas = all(
                dato["cuota"].strip()
                for dato in datos[:3]
            )

            if not cuotas_validas:
                pagina.wait_for_timeout(200)
                continue

            resultado["cuota_local"] = convertir_cuota(
                datos[0]["cuota"]
            )

            resultado["cuota_empate"] = convertir_cuota(
                datos[1]["cuota"]
            )

            resultado["cuota_visitante"] = convertir_cuota(
                datos[2]["cuota"]
            )

            resultado["estado"] = "Disponible"

            print("[HTML] Resultado final encontrado:")
            
            for dato in datos[:3]:
                print(
                    f"   {dato['nombre']}: {dato['cuota']}"
                )

            return resultado

            pagina.wait_for_timeout(200)

        print(
            f"[HTML] No se encontraron cuotas válidas "
            f"para {nombre_partido}"
        )

        return resultado

    except Exception as error:

        print("[ERROR HTML RESULTADO FINAL]", repr(error))

        return resultado


def convertir_cuota(od):

    od = str(od).strip()

    if not od:
        return None

    try:

        if "/" in od:

            numerador, denominador = od.split("/", 1)

            decimal = (
                float(numerador) / float(denominador)
            ) + 1

        else:

            decimal = float(od)

        return round(decimal, 3)

    except (ValueError, ZeroDivisionError):

        return od


def analizar_cuotas_mejoradas(texto, fi_esperado):

    resultado = {
        "cuota_local": None,
        "cuota_empate": None,
        "cuota_visitante": None,
        "estado": "No disponible"
    }

    if not texto:
        return resultado

    mercado_actual = None
    fi_validado = False
    selecciones = []

    for bloque in texto.split("|"):

        bloque = bloque.strip()

        if not bloque:
            continue

        tipo = bloque.split(";", 1)[0]
        datos = extraer_campos(bloque)

        if tipo == "MG":

            mercado_actual = (
                datos.get("ID") == "4001"
            )

        elif tipo == "MA" and mercado_actual:

            fi_respuesta = datos.get("FI", "")
            id_mercado = datos.get("MA", "")

            if (
                fi_respuesta == fi_esperado
                and id_mercado == "4001"
            ):
                fi_validado = True
            else:
                return resultado

        elif tipo == "PA" and mercado_actual and fi_validado:

            etiqueta = datos.get("N2", "")
            cuota = convertir_cuota(datos.get("OD", ""))

            estado = (
                "Suspendida"
                if datos.get("SU") == "1"
                else "Disponible"
            )

            if etiqueta == "1":
                resultado["cuota_local"] = cuota

            elif etiqueta == "X":
                resultado["cuota_empate"] = cuota

            elif etiqueta == "2":
                resultado["cuota_visitante"] = cuota

            selecciones.append(estado)

    if selecciones:

        if all(estado == "Suspendida" for estado in selecciones):
            resultado["estado"] = "Suspendida"

        else:
            resultado["estado"] = "Disponible"

    return resultado


def analizar_doble_oportunidad(texto, fi_esperado):

    resultado = []

    if not texto:
        return resultado

    mercado_actual = None
    fi_validado = False

    for bloque in texto.split("|"):

        bloque = bloque.strip()

        if not bloque:
            continue

        tipo = bloque.split(";", 1)[0]
        datos = extraer_campos(bloque)

        if tipo == "MG":

            mercado_actual = (
                datos.get("ID") == "10114"
            )

        elif tipo == "MA" and mercado_actual:

            fi_respuesta = datos.get("FI", "")
            id_mercado = datos.get("MA", "")

            if (
                fi_respuesta == fi_esperado
                and id_mercado == "10114"
            ):
                fi_validado = True
            else:
                return []

        elif tipo == "PA" and mercado_actual and fi_validado:

            resultado.append({
                "seleccion": datos.get("NA", ""),
                "etiqueta": datos.get("N2", ""),
                "cuota_decimal": convertir_cuota(
                    datos.get("OD", "")
                ),
                "estado": (
                    "Suspendida"
                    if datos.get("SU") == "1"
                    else "Disponible"
                )
            })

    return resultado



# ==================================================
# ANALIZAR DETALLE Y ADAPTAR A FORMATO ESTRUCTURADO
# ==================================================



def iniciar_sesion_bet365(pagina):

    if not BET365_USER or not BET365_PASSWORD:
        print("[LOGIN] Faltan credenciales en .env")
        return False

    print("\n[LOGIN] Comprobando formulario...")

    try:
        usuario = pagina.locator(
            'input[placeholder="Usuario o correo electrónico"]'
        )

        contraseña = pagina.locator(
            'input[placeholder="Contraseña"]'
        )

        # PRIMER ACCEDER: abrir formulario
        if not usuario.is_visible():

            print("[LOGIN] Abriendo formulario...")

            pagina.get_by_text(
                "Acceder", exact=True
            ).first.click(timeout=3000)

            usuario.wait_for(
                state="visible",
                timeout=3000
            )

        print("[LOGIN] Formulario detectado.")

        # Completar credenciales
        contraseña.wait_for(
            state="visible",
            timeout=3000
        )

        usuario.fill(BET365_USER)
        contraseña.fill(BET365_PASSWORD)

        print("[LOGIN] Credenciales completadas.")

        # SEGUNDO ACCEDER: enviar formulario
        botones = pagina.get_by_text(
            "Acceder", exact=True
        )

        botones.last.click(timeout=3000)

        print("[LOGIN] Credenciales enviadas.")

        pagina.wait_for_timeout(3000)

        if usuario.is_visible():
            print("[LOGIN] El formulario sigue visible.")
            print("[LOGIN] Revisar credenciales o verificaciones.")
            return False

        print("[LOGIN] Formulario cerrado.")
        print("[LOGIN] Inicio de sesión aparentemente completado.")

        return True

    except Exception as error:

        print("[LOGIN] Error:", repr(error))
        return False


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

        contexto = p.chromium.launch_persistent_context(
            user_data_dir=PERFIL_BET365,
            headless=False,
            viewport={"width": 1366, "height": 768},
            executable_path=BRAVE if BRAVE else None,
            args=["--disable-blink-features=AutomationControlled"]
        )

        try:
            # Mantener una sola pestaña
            paginas = contexto.pages

            if paginas:
                pagina = paginas[0]

                for pestana in paginas[1:]:
                    try:
                        pestana.close()
                    except Exception:
                        pass
            else:
                pagina = contexto.new_page()

            print(
                f"[NAVEGADOR] Pestañas activas: "
                f"{len(contexto.pages)}"
            )

            pagina.on("request", escuchar_solicitudes)
            pagina.on("response", escuchar_respuestas)
            print("\n[1] Abriendo Bet365...")

            contenido_upcoming = None
            contenidos_upcoming = []

            try:
                pagina.goto(
                    URL_UPCOMING,
                    wait_until="domcontentloaded",
                    timeout=60000
                )
            except Exception as error:
                print("[AVISO]", error)

            # ==========================================
            # LOGIN AUTOMATICO
            # ==========================================

            print("\n[2] Iniciando sesión...")

            if not iniciar_sesion_bet365(pagina):

                print(
                    "[AVISO] No se pudo completar el inicio de sesión. "
                    "Se continuará con la extracción."
                )

            else:

                print("[LOGIN] Inicio de sesión aparentemente completado.")

            print("[LOGIN] Continuando con el proceso.")

            print("[LOGIN] Continuando con la extracción.")

            if not esperar_respuesta(
                pagina,
                "upcoming",
                TIEMPO_UPCOMING
            ):
                print(
                    "[AVISO] No se recibió respuesta upcoming. "
                    "Se continuará intentando actualizar la página."
                )

            contenido_anterior = contenido_upcoming

            # ==========================================
            # ACTUALIZAR PARTIDOS
            # ==========================================

            print("\n[3] Actualizando lista de partidos...")

            contenido_upcoming = None

            try:
                pagina.reload(
                    wait_until="domcontentloaded",
                    timeout=60000
                )
            except Exception as error:
                print("[AVISO]", error)

            if not esperar_respuesta(
                pagina,
                "upcoming",
                TIEMPO_UPCOMING
            ):
                contenido_upcoming = contenido_anterior

            # ==========================================
            # DESPLEGAR COMPETICIONES
            # ==========================================

            print("\n[4] Buscando competiciones...")

            desplegar_competiciones(pagina)

            # ==========================================
            # UNIFICAR PARTIDOS
            # ==========================================

            print("\n" + "=" * 65)
            print("UNIFICANDO PARTIDOS")
            print("=" * 65)

            partidos_unificados = {}

            for respuesta in contenidos_upcoming:

                for partido in extraer_partidos(respuesta):

                    fi = partido["FI"]

                    if fi not in partidos_unificados:

                        partidos_unificados[fi] = partido

                    else:

                        existente = partidos_unificados[fi]

                        for campo, valor in partido.items():

                            if valor and not existente.get(campo):
                                existente[campo] = valor

            if not partidos_unificados and contenido_upcoming:
                for partido in extraer_partidos(contenido_upcoming):
                    partidos_unificados[partido["FI"]] = partido


            # ==========================================
            # FILTRAR PARTIDOS DE HOY Y MAÑANA
            # ==========================================

            partidos = list(partidos_unificados.values())
            diagnostico_fechas(partidos)
            print("\n[DIAGNOSTICO] Comprobando fechas recuperadas:")

            for partido in partidos[:15]:

                print(
                    f"FI={partido.get('FI')} | "
                    f"Partido={partido.get('Partido')} | "
                    f"BC={repr(partido.get('BC'))}"
                )

            print("\n[DIAGNOSTICO] Distribución de fechas:")

            fechas_encontradas = {}
            print("\n========== VERIFICACIÓN DE FECHAS ==========")
            for partido in partidos:


                print(        f"FI={partido['FI']} | "
                        f"PARTIDO={partido['Partido']} | "
                        f"BC={partido['BC']}")

                bc = partido.get("BC", "")

                if bc:
                    dia = bc[:8]
                else:
                    dia = "SIN FECHA"

                fechas_encontradas[dia] = (
                    fechas_encontradas.get(dia, 0) + 1
                )

            for fecha, cantidad in sorted(fechas_encontradas.items()):

                print(f"{fecha}: {cantidad} partidos")


            hoy = datetime.now().date()
            manana = hoy + timedelta(days=1)

            fechas_permitidas = {
                hoy.strftime("%Y%m%d"),
                manana.strftime("%Y%m%d")
            }

            partidos_filtrados = []
            partidos_excluidos = 0

            for partido in partidos:

                fecha_partido = partido.get("BC", "")

                # BC tiene formato YYYYMMDDHHMMSS
                fecha_dia = fecha_partido[:8]

                if fecha_dia in fechas_permitidas:

                    partidos_filtrados.append(partido)

                else:

                    partidos_excluidos += 1

            partidos = partidos_filtrados
            total = len(partidos)

            print("\n" + "=" * 65)
            print("FILTRO DE FECHAS")
            print("=" * 65)

            print(f"Fecha de hoy: {hoy.strftime('%d/%m/%Y')}")
            print(f"Fecha de mañana: {manana.strftime('%d/%m/%Y')}")

            print(f"Partidos originales: {len(partidos_unificados)}")
            print(f"Partidos excluidos: {partidos_excluidos}")
            print(f"Partidos seleccionados: {total}")

            print("=" * 65)

            if not partidos:
                print("[ERROR] No hay partidos para hoy ni mañana.")
                return


            if not partidos:
                print("[ERROR] No hay partidos para procesar.")
                return


            
                
            # ==========================================
            # RECORRER PARTIDOS Y EXTRAER RESULTADO FINAL
            # ==========================================

            print("\n" + "=" * 65)
            print("INICIANDO EXTRACCIÓN HTML DE RESULTADO FINAL")
            print("=" * 65)

            for indice, partido_upcoming in enumerate(partidos, 1):

                fi = partido_upcoming["FI"]

                url_partido = (
                    f"https://www.bet365.pe/#/AC/B1/C1/"
                    f"D8/E{fi}/F3/I1/"
                )

                print(
                    f"\n[{indice}/{total}] Consultando FI: "
                    f"{fi} ({partido_upcoming.get('Partido')})"
                )

                try:

                    # Navegar al partido
                    pagina.goto(
                        url_partido,
                        wait_until="commit",
                        timeout=12000
                    )

                except Exception as error:

                    print("[AVISO] Navegación:", repr(error))

                # Preparar estructura del partido
                datos_partido = {
                    "FI": fi,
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

                    "resultado_final_cuotas_mejoradas": {
                        "cuota_local": None,
                        "cuota_empate": None,
                        "cuota_visitante": None,
                        "estado": "No disponible"
                    },

                    "doble_oportunidad": []
                }

                # Extraer mercado desde HTML
                resultado = extraer_resultado_final_html(
                    pagina,
                    partido_upcoming,
                    timeout=TIEMPO_MERCADO
                )

                # Si no se encontraron las cuotas, saltar al siguiente partido
                if resultado["estado"] != "Disponible":

                    print(
                        f"[OMITIDO] No se pudo obtener Resultado final "
                        f"para FI={fi}. Pasando al siguiente partido."
                    )

                    continue

                datos_partido["resultado_partido"] = resultado

                datos_partido["resultado_partido"] = resultado

                # Guardar nombres de los equipos a partir de las selecciones
                # cuando el mercado esté disponible

                encabezado = pagina.locator(".rrb-44").filter(
                    has_text=re.compile(r"^Resultado final$")
                ).first

                try:

                    nombres = encabezado.evaluate("""
                        encabezado => {

                            const bloque = encabezado.closest('.rrb-29');

                            if (!bloque) return [];

                            return [
                                ...bloque.querySelectorAll('.rrb-c5')
                            ].map(el => el.innerText.trim());

                        }
                    """)

                    if len(nombres) >= 3:

                        datos_partido["local"] = nombres[0]
                        datos_partido["visitante"] = nombres[2]

                except Exception:
                    pass

                partidos_json_final.append(datos_partido)

                print(f"👉 {datos_partido['partido']}")

                print(
                    f"   RESULTADO FINAL -> "
                    f"[Local: {resultado['cuota_local']} | "
                    f"Empate: {resultado['cuota_empate']} | "
                    f"Visitante: {resultado['cuota_visitante']}]"
                )

                print(f"   Estado: {resultado['estado']}")

            print("\n[OK] Recorrido de partidos finalizado.")

    


            # ==========================================
            # GUARDAR JSON
            # ==========================================

            with ARCHIVO_JSON_SALIDA.open(
                "w",
                encoding="utf-8"
            ) as archivo:

                json.dump(
                    partidos_json_final,
                    archivo,
                    indent=4,
                    ensure_ascii=False
                )

            tiempo_fin_global = time.monotonic()
            tiempo_total = tiempo_fin_global - tiempo_inicio_global

            minutos = int(tiempo_total // 60)
            segundos = int(tiempo_total % 60)

            print("\nPROCESO TERMINADO")
            print("-" * 65)

            print(
                f"Partidos procesados correctamente: "
                f"{len(partidos_json_final)}"
            )

            print(f"Partidos fallidos: {len(partidos_fallidos)}")

            print(
                f"Archivo JSON generado: "
                f"{ARCHIVO_JSON_SALIDA.resolve()}"
            )

            print(
                f"\n⏱️ [TIEMPO TOTAL]: "
                f"{minutos}m {segundos}s "
                f"({tiempo_total:.2f} segundos)"
            )

        finally:
             
            contexto.close()


if __name__ == "__main__":
    main()

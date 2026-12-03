import os
import re
import json
import time
import unicodedata
from pathlib import Path
from urllib.parse import unquote
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo  # En Windows: pip install tzdata

from playwright.sync_api import sync_playwright
from dotenv import load_dotenv

# ==================================================
# CONFIGURACION
# ==================================================

URL_UPCOMING = "https://www.bet365.pe/#/HO/"

RUTAS_BRAVE = [
    r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
    os.path.expandvars(
        r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\Application\brave.exe"
    ),
]
BRAVE = next((r for r in RUTAS_BRAVE if os.path.exists(r)), None)

load_dotenv()
BET365_USER = os.getenv("BET365_USER")
BET365_PASSWORD = os.getenv("BET365_PASSWORD")

ARCHIVO_JSON_SALIDA = Path("./data/bet365.json")
CARPETA_DEBUG = Path("./debug")
PERFIL_BET365 = os.path.abspath("./perfil_bet365")

# Tiempos (segundos)
TIEMPO_UPCOMING = 3
TIMEOUT_RECARGA = 15000
TIMEOUT_PARTIDO = 1        # primera pasada (rápida)
TIMEOUT_REINTENTO = 8      # segunda pasada, solo para los fallidos

# Fechas
# BC viene normalmente en UTC. Si al comparar con un partido conocido
# ves que está en hora local, cambia a: ZoneInfo("America/Lima")
BC_ZONA = timezone.utc
ZONA_LOCAL = ZoneInfo("America/Lima")
SOLO_HOY_Y_MANANA = True   # además de "no iniciado"

# Selectores (Bet365 los cambia seguido: si el script deja de
# encontrar cosas, revisa primero estos)
SEL_COMPETICION = ".rrc-39"
SEL_COMPETICION_NOMBRE = ".rrc-559"
SEL_BLOQUE_COMP = ".rrc-5f8"
SEL_BLOQUE_COMP_NOMBRE = ".rrc-4e3"
SEL_PARTIDO_EN_COMP = ".rrc-3a"
SEL_MERCADO_ENCABEZADO = ".rrb-44"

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

# Equipos (local, visitante) del último partido leído del DOM.
# Sirve para detectar que la página todavía muestra el partido anterior.
ultima_firma = None


# ==================================================
# UTILIDADES: FECHAS
# ==================================================

def inicio_utc(bc):
    if not re.fullmatch(r"\d{14}", bc or ""):
        return None
    dt = datetime.strptime(bc, "%Y%m%d%H%M%S").replace(tzinfo=BC_ZONA)
    return dt.astimezone(timezone.utc)


def no_ha_comenzado(partido):
    dt = inicio_utc(partido.get("BC"))
    return dt is not None and dt > datetime.now(timezone.utc)


def es_hoy_o_manana(partido):
    dt = inicio_utc(partido.get("BC"))
    if dt is None:
        return False
    hoy = datetime.now(ZONA_LOCAL).date()
    return dt.astimezone(ZONA_LOCAL).date() in {hoy, hoy + timedelta(days=1)}


# ==================================================
# UTILIDADES: COMPARACION DE NOMBRES
# ==================================================

STOP = {"fc", "cf", "de", "del", "la", "el", "club", "sc", "ac", "as",
        "ud", "cd", "rc"}


def normalizar(t):
    t = unicodedata.normalize("NFD", t or "")
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9 ]", " ", t.lower())


# Nombres que cambian entre español e inglés (agrega los que vayas viendo)
ALIAS = {"niza": "nice"}


def tokens(t):
    return {ALIAS.get(x, x) for x in normalizar(t).split()
            if x not in STOP and len(x) > 1}


def equipos_coinciden(esperado, visto):
    a, b = tokens(esperado), tokens(visto)
    if a & b:
        return True
    return any(x.startswith(y) or y.startswith(x) for x in a for y in b)


# ==================================================
# ESCUCHAR SOLICITUDES / RESPUESTAS
# ==================================================

def escuchar_solicitudes(request):
    global nombres_competiciones_por_id

    url = request.url
    if "homepagecontentapi/pod" not in url:
        return

    coincidencia = re.search(r"#E(\d+)#", unquote(url))
    id_competicion = coincidencia.group(1) if coincidencia else "GENERAL"

    if id_competicion != "GENERAL" and competicion_en_proceso:
        nombres_competiciones_por_id[id_competicion] = competicion_en_proceso

    print(f"[REQUEST] {competicion_en_proceso or 'GENERAL'} | ID={id_competicion}")


def escuchar_respuestas(response):
    global contenido_upcoming

    url = response.url
    if "homepagecontentapi/pod" not in url:
        return

    contenido = ""
    try:
        if response.status == 200:
            contenido = response.text()
    except Exception as error:
        print("[ERROR LEYENDO UPCOMING]", repr(error))

    partidos = extraer_partidos(contenido) if contenido else []

    respuestas_upcoming_eventos.append({
        "id": "GENERAL",
        "status": response.status,
        "contenido": contenido,
        "url": url,
    })

    print(f"[UPCOMING] HTTP={response.status} | "
          f"{len(contenido):,} caracteres | {len(partidos)} partidos")

    if response.status == 200:
        for partido in partidos:
            bi = partido.get("BI", "")
            if not bi:
                continue
            if competicion_en_proceso:
                nombres_competiciones_por_id[bi] = competicion_en_proceso
            partidos_por_competicion.setdefault(bi, {})[partido["FI"]] = partido

    if response.status == 200 and len(contenido) > 100:
        contenido_upcoming = contenido
        if contenido not in contenidos_upcoming:
            contenidos_upcoming.append(contenido)


# ==================================================
# PARSEO DE RESPUESTAS
# ==================================================

def extraer_campos(bloque):
    campos = {}
    for m in REGEX_CAMPOS.finditer(bloque):
        clave, valor = m.group(1), m.group(2).strip()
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
        if tipo not in ("PA", "EV"):
            continue

        datos = extraer_campos(bloque)
        fi = datos.get("FI", "").strip()
        if not fi.isdigit():
            continue

        nombre = (datos.get("FD") or datos.get("EX") or "").strip()
        local = datos.get("NA", "").strip()
        visitante = datos.get("N2", "").strip()

        if not nombre and not (local and visitante):
            continue

        if fi not in partidos:
            partidos[fi] = {"FI": fi, "Partido": "", "N2": "",
                            "N3": "", "BC": "", "BI": ""}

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

        bi = datos.get("BI", "").strip()
        if bi:
            partido["BI"] = bi

    return list(partidos.values())


def convertir_cuota(od):
    od = str(od).strip()
    if not od:
        return None
    try:
        if "/" in od:
            num, den = od.split("/", 1)
            return round(float(num) / float(den) + 1, 3)
        return round(float(od), 3)
    except (ValueError, ZeroDivisionError):
        return od


# ==================================================
# ESPERAS
# ==================================================

def esperar_respuesta(pagina, timeout=5):
    inicio = time.monotonic()
    while time.monotonic() - inicio < timeout:
        if contenido_upcoming and len(contenido_upcoming) > 1000:
            return True
        pagina.wait_for_timeout(100)
    return False


def esperar_competiciones(pagina, timeout=5):
    print("[ESPERA] Buscando encabezados de competiciones...")
    inicio = time.monotonic()
    while time.monotonic() - inicio < timeout:
        try:
            cantidad = pagina.locator(SEL_COMPETICION).count()
            if cantidad > 0:
                print(f"[OK] {cantidad} competiciones detectadas.")
                return True
        except Exception as error:
            print("[AVISO] Error leyendo encabezados:", repr(error))
        pagina.wait_for_timeout(100)
    print("[AVISO] Tiempo agotado buscando competiciones.")
    return False


def esperar_respuesta_competicion(pagina, indice_anterior, timeout=15):
    inicio = time.monotonic()
    while time.monotonic() - inicio < timeout:
        if len(respuestas_upcoming_eventos) > indice_anterior:
            respuesta = respuestas_upcoming_eventos[indice_anterior]

            if respuesta["status"] != 200:
                print(f"[ERROR HTTP] {respuesta['status']}")
                return False, 0

            partidos = extraer_partidos(respuesta["contenido"])
            if partidos:
                return True, len(partidos)

            print("[RESPUESTA SIN EVENTOS]")
            return False, 0

        pagina.wait_for_timeout(100)

    print("[TIMEOUT] No llegó ninguna respuesta upcoming.")
    return False, 0


# ==================================================
# COMPETICIONES
# ==================================================

def obtener_estado_competicion(pagina, nombre):
    return pagina.evaluate("""
        ([nombre, selBloque, selNombre, selPartido]) => {
            const bloques = [...document.querySelectorAll(selBloque)];
            const bloque = bloques.find(el =>
                el.querySelector(selNombre)?.innerText.trim() === nombre
            );
            if (!bloque) return null;

            const contenido = bloque.parentElement?.nextElementSibling;
            if (!contenido) return null;

            const estilo = window.getComputedStyle(contenido);
            const visible =
                estilo.display !== 'none' &&
                estilo.visibility !== 'hidden' &&
                contenido.getBoundingClientRect().height > 0;

            return {
                abierta: visible,
                partidos: contenido.querySelectorAll(selPartido).length
            };
        }
    """, [nombre, SEL_BLOQUE_COMP, SEL_BLOQUE_COMP_NOMBRE, SEL_PARTIDO_EN_COMP])


def abrir_competicion(pagina, nombre):
    global competicion_en_proceso

    estado = obtener_estado_competicion(pagina, nombre)
    if estado is None:
        return False, 0
    if estado["abierta"]:
        return True, estado["partidos"]

    try:
        indice = pagina.locator(SEL_COMPETICION).evaluate_all(
            """(elementos, [nombre, selNombre]) => elementos.findIndex(el =>
                el.querySelector(selNombre)?.innerText.trim() === nombre
            )""",
            [nombre, SEL_COMPETICION_NOMBRE],
        )

        if indice == -1:
            print("[ERROR] Competición no encontrada.")
            return False, 0

        encabezado = (pagina.locator(SEL_COMPETICION).nth(indice)
                      .locator(SEL_COMPETICION_NOMBRE))

        cantidad_anterior = len(respuestas_upcoming_eventos)
        competicion_en_proceso = nombre

        print(f"[CLIC] Desplegando: {nombre}")
        encabezado.click(timeout=5000)

        exito, cantidad = esperar_respuesta_competicion(
            pagina, cantidad_anterior, timeout=15
        )
        competicion_en_proceso = None

        if exito:
            print(f"[OK] {nombre} | {cantidad} eventos recibidos")
            return True, cantidad
        return False, 0

    except Exception as error:
        competicion_en_proceso = None
        print(f"[ERROR ABRIENDO {nombre}]:", repr(error))
        return False, 0


def recuperar_pagina(pagina):
    global contenido_upcoming

    print("[RECUPERACION] Recargando Bet365...")
    contenido_upcoming = None

    try:
        pagina.reload(wait_until="domcontentloaded", timeout=TIMEOUT_RECARGA)
        pagina.locator(SEL_COMPETICION).first.wait_for(
            state="attached", timeout=25000
        )
        esperar_respuesta(pagina, TIEMPO_UPCOMING)
        pagina.wait_for_timeout(1000)
        print("[RECUPERACION] Página recuperada.")
        return True
    except Exception as error:
        print("[RECUPERACION] No se pudo recuperar:", repr(error))
        return False


def imprimir_resumen_competiciones():
    print("\n" + "=" * 75)
    print("INFORME: PARTIDOS POR COMPETICION")
    print("=" * 75)

    total = 0
    for id_comp, partidos_dict in partidos_por_competicion.items():
        nombre = nombres_competiciones_por_id.get(id_comp, "Desconocida")
        print(f"{nombre} (ID {id_comp}): {len(partidos_dict)} partidos")
        total += len(partidos_dict)

    print(f"\nCompeticiones con partidos: {len(partidos_por_competicion)}")
    print(f"Total de partidos recuperados: {total}")
    print("=" * 75)


def desplegar_competiciones(pagina):
    print("\n" + "=" * 65)
    print("DESPLIEGUE AUTOMATICO DE COMPETICIONES")
    print("=" * 65)

    esperar_competiciones(pagina, timeout=5)

    try:
        nombres = pagina.locator(SEL_COMPETICION).evaluate_all(
            """(elementos, selNombre) => elementos.map(el =>
                el.querySelector(selNombre)?.innerText.trim() || ''
            ).filter(Boolean)""",
            SEL_COMPETICION_NOMBRE,
        )
    except Exception as error:
        print("[AVISO] Error recuperando competiciones:", repr(error))
        nombres = []

    if not nombres:
        print("[AVISO] No se pudieron recuperar competiciones. "
              "Se continúa con lo ya capturado.")
        return

    print(f"Competiciones detectadas: {len(nombres)}")

    cerradas = []
    for nombre in nombres:
        estado = obtener_estado_competicion(pagina, nombre)
        if estado is None:
            print(f"[AVISO] No se pudo identificar: {nombre}")
            continue
        if not estado["abierta"]:
            cerradas.append(nombre)

    print(f"Inicialmente cerradas: {len(cerradas)}")

    abiertas = 0
    fallidas = 0

    for i, nombre in enumerate(cerradas, 1):
        print("\n" + "-" * 65)
        print(f"[{i}/{len(cerradas)}] COMPETICION: {nombre}")
        print("-" * 65)

        try:
            exito, cantidad = abrir_competicion(pagina, nombre)
            if exito:
                abiertas += 1
            else:
                print(f"[FALLO] {nombre}")
                fallidas += 1
                recuperar_pagina(pagina)

            pagina.wait_for_timeout(300)

        except Exception as error:
            print(f"[ERROR GENERAL] {nombre}: {repr(error)}")
            fallidas += 1
            recuperar_pagina(pagina)

    print("\n" + "=" * 65)
    print("DESPLIEGUE FINALIZADO")
    print(f"Abiertas: {abiertas} | Fallidas: {fallidas} | "
          f"Respuestas acumuladas: {len(contenidos_upcoming)}")
    print("=" * 65)

    imprimir_resumen_competiciones()


# ==================================================
# EXTRACCION DEL MERCADO "RESULTADO FINAL"
# ==================================================

# Bet365 a veces sirve la página en inglés: aceptar ambos nombres.
# (Comparación exacta, así no entra "Full Time Result – Enhanced Prices")
NOMBRES_MERCADO = ["resultado final", "full time result"]

JS_RESULTADO = """
([selEnc, nombres]) => {
  for (const enc of document.querySelectorAll(selEnc)) {
    if (!nombres.includes(enc.innerText.trim().toLowerCase())) continue;
    const bloque = enc.closest('.rrb-29');
    if (!bloque) continue;
    return {
      sel: [...bloque.querySelectorAll('.rrb-89')].map(e => ({
        nombre: e.querySelector('.rrb-c5')?.innerText.trim() || '',
        cuota:  e.querySelector('.rrb-18')?.innerText.trim() || ''
      }))
    };
  }
  return null;
}
"""


def guardar_diagnostico(pagina, fi, motivo):
    try:
        CARPETA_DEBUG.mkdir(parents=True, exist_ok=True)
        pagina.screenshot(path=str(CARPETA_DEBUG / f"{fi}.png"))
        headers = pagina.evaluate(
            "(sel) => [...document.querySelectorAll(sel)]"
            ".map(e => e.innerText.trim())",
            SEL_MERCADO_ENCABEZADO,
        )
        print(f"[DEBUG] FI={fi} | motivo={motivo}")
        print(f"[DEBUG] Encabezados en pantalla: {headers}")
        print(f"[DEBUG] Captura: debug/{fi}.png")
    except Exception as e:
        print("[DEBUG] No se pudo guardar diagnóstico:", repr(e))


def extraer_resultado_final_html(pagina, partido, timeout=8):
    global ultima_firma

    vacio = {"cuota_local": None, "cuota_empate": None,
             "cuota_visitante": None, "estado": "No disponible",
             "local": "", "visitante": "", "motivo": ""}

    equipos = re.split(r"\s+v(?:s\.?)?\s+", partido.get("Partido", ""),
                       maxsplit=1, flags=re.IGNORECASE)
    if len(equipos) != 2:
        vacio["motivo"] = "no se pudo separar equipos"
        return vacio

    esp_local, esp_visit = equipos[0].strip(), equipos[1].strip()
    fin = time.monotonic() + timeout
    motivo = "no apareció el mercado 'Resultado final'"
    intento_expandir = False

    while time.monotonic() < fin:
        try:
            datos = pagina.evaluate(
                JS_RESULTADO, [SEL_MERCADO_ENCABEZADO, NOMBRES_MERCADO]
            )
        except Exception:
            datos = None

        if not datos:
            pagina.wait_for_timeout(200)
            continue

        sel = datos["sel"]

        # Mercado encontrado pero colapsado: expandirlo una vez
        if len(sel) < 3:
            motivo = "mercado colapsado o sin selecciones"
            if not intento_expandir:
                intento_expandir = True
                try:
                    pagina.locator(SEL_MERCADO_ENCABEZADO).filter(
                        has_text=re.compile(
                            r"^\s*(Resultado final|Full Time Result)\s*$", re.I
                        )
                    ).first.click(timeout=1500)
                except Exception:
                    pass
            pagina.wait_for_timeout(300)
            continue

        firma = (sel[0]["nombre"], sel[2]["nombre"])
        coincide = (equipos_coinciden(esp_local, sel[0]["nombre"])
                    or equipos_coinciden(esp_visit, sel[2]["nombre"]))

        # Si no coincide ningún equipo, o la página sigue mostrando el
        # partido anterior, esperar a que cargue el correcto
        if not coincide or firma == ultima_firma:
            motivo = (f"DOM de otro partido: vi '{sel[0]['nombre']}' / "
                      f"'{sel[2]['nombre']}', esperaba "
                      f"'{esp_local}' / '{esp_visit}'")
            pagina.wait_for_timeout(250)
            continue

        if not all(s["cuota"] for s in sel[:3]):
            motivo = "cuotas vacías (mercado suspendido o bloqueado)"
            pagina.wait_for_timeout(250)
            continue

        ultima_firma = firma
        return {
            "cuota_local": convertir_cuota(sel[0]["cuota"]),
            "cuota_empate": convertir_cuota(sel[1]["cuota"]),
            "cuota_visitante": convertir_cuota(sel[2]["cuota"]),
            "estado": "Disponible",
            "local": sel[0]["nombre"],
            "visitante": sel[2]["nombre"],
            "motivo": "",
        }

    vacio["motivo"] = motivo
    return vacio


def procesar_partido(pagina, partido, timeout):
    fi = partido["FI"]

    # Revisar de nuevo: el recorrido dura minutos
    if not no_ha_comenzado(partido):
        print(f"[SALTADO] FI={fi} ya comenzó.")
        return None, "ya comenzó"

    try:
        pagina.goto(
            f"https://www.bet365.pe/#/AC/B1/C1/D8/E{fi}/F3/I1/",
            wait_until="commit",
            timeout=12000,
        )
    except Exception as error:
        print("[AVISO] Navegación:", repr(error))

    resultado = extraer_resultado_final_html(pagina, partido, timeout=timeout)

    if resultado["estado"] != "Disponible":
        guardar_diagnostico(pagina, fi, resultado["motivo"])
        return None, resultado["motivo"]

    dt = inicio_utc(partido.get("BC"))

    datos = {
        "FI": fi,
        "partido": partido.get("Partido", ""),
        "local": resultado["local"],
        "visitante": resultado["visitante"],
        "fecha": partido.get("BC", ""),
        "fecha_lima": (dt.astimezone(ZONA_LOCAL).isoformat()
                       if dt else ""),
        "resultado_partido": {
            "cuota_local": resultado["cuota_local"],
            "cuota_empate": resultado["cuota_empate"],
            "cuota_visitante": resultado["cuota_visitante"],
            "estado": resultado["estado"],
        },
    }

    print(f"👉 {datos['partido']} -> "
          f"[L: {resultado['cuota_local']} | "
          f"E: {resultado['cuota_empate']} | "
          f"V: {resultado['cuota_visitante']}]")

    return datos, None


# ==================================================
# LOGIN
# ==================================================

def iniciar_sesion_bet365(pagina):
    if not BET365_USER or not BET365_PASSWORD:
        print("[LOGIN] Faltan credenciales en .env")
        return False

    print("\n[LOGIN] Comprobando estado de sesión...")

    try:
        botones = pagina.get_by_text("Acceder", exact=True)

        # Dar tiempo a que cargue la cabecera antes de decidir
        try:
            botones.first.wait_for(state="visible", timeout=5000)
        except Exception:
            print("[LOGIN] No hay botón 'Acceder': sesión ya iniciada.")
            return True

        usuario = pagina.locator(
            'input[placeholder="Usuario o correo electrónico"]'
        )
        contrasena = pagina.locator('input[placeholder="Contraseña"]')

        if not usuario.is_visible():
            print("[LOGIN] Abriendo formulario...")
            botones.first.click(timeout=3000)
            usuario.wait_for(state="visible", timeout=3000)

        contrasena.wait_for(state="visible", timeout=3000)
        usuario.fill(BET365_USER)
        contrasena.fill(BET365_PASSWORD)

        pagina.get_by_text("Acceder", exact=True).last.click(timeout=3000)
        print("[LOGIN] Credenciales enviadas.")
        pagina.wait_for_timeout(3000)

        if usuario.is_visible():
            print("[LOGIN] El formulario sigue visible. "
                  "Revisar credenciales o verificaciones.")
            return False

        print("[LOGIN] Inicio de sesión completado.")
        return True

    except Exception as error:
        print("[LOGIN] Error:", repr(error))
        return False


# ==================================================
# GUARDADO
# ==================================================

def guardar_json(datos):
    ARCHIVO_JSON_SALIDA.parent.mkdir(parents=True, exist_ok=True)
    tmp = ARCHIVO_JSON_SALIDA.with_suffix(".tmp")
    tmp.write_text(
        json.dumps(datos, indent=4, ensure_ascii=False),
        encoding="utf-8",
    )
    tmp.replace(ARCHIVO_JSON_SALIDA)


# ==================================================
# PROGRAMA PRINCIPAL
# ==================================================

def main():
    global respuestas_upcoming_eventos, partidos_por_competicion
    global nombres_competiciones_por_id, competicion_en_proceso
    global contenido_upcoming, contenidos_upcoming

    print("=" * 65)
    print("BET365 - EXTRACCION A JSON ESTRUCTURADO")
    print("=" * 65)

    respuestas_upcoming_eventos = []
    partidos_por_competicion = {}
    nombres_competiciones_por_id = {}
    competicion_en_proceso = None
    contenido_upcoming = None
    contenidos_upcoming = []

    inicio_global = time.monotonic()
    partidos_json_final = []
    partidos_fallidos = []

    with sync_playwright() as p:

        contexto = p.chromium.launch_persistent_context(
            user_data_dir=PERFIL_BET365,
            headless=False,
            viewport={"width": 1366, "height": 768},
            executable_path=BRAVE if BRAVE else None,
            args=["--disable-blink-features=AutomationControlled"],
        )

        try:
            paginas = contexto.pages
            if paginas:
                pagina = paginas[0]
                for extra in paginas[1:]:
                    try:
                        extra.close()
                    except Exception:
                        pass
            else:
                pagina = contexto.new_page()

            pagina.on("request", escuchar_solicitudes)
            pagina.on("response", escuchar_respuestas)

            # [1] Abrir
            print("\n[1] Abriendo Bet365...")
            try:
                pagina.goto(URL_UPCOMING, wait_until="domcontentloaded",
                            timeout=60000)
            except Exception as error:
                print("[AVISO]", error)

            # [2] Login
            print("\n[2] Iniciando sesión...")
            if not iniciar_sesion_bet365(pagina):
                print("[AVISO] Login no completado. Se continúa igual.")

            if not esperar_respuesta(pagina, TIEMPO_UPCOMING):
                print("[AVISO] No se recibió respuesta upcoming todavía.")

            contenido_anterior = contenido_upcoming

            # [3] Recargar
            print("\n[3] Actualizando lista de partidos...")
            contenido_upcoming = None
            try:
                pagina.reload(wait_until="domcontentloaded", timeout=60000)
            except Exception as error:
                print("[AVISO]", error)

            if not esperar_respuesta(pagina, TIEMPO_UPCOMING):
                contenido_upcoming = contenido_anterior

            # [4] Competiciones
            print("\n[4] Buscando competiciones...")
            desplegar_competiciones(pagina)

            # [5] Unificar
            print("\n" + "=" * 65)
            print("UNIFICANDO PARTIDOS")
            print("=" * 65)

            unificados = {}
            for respuesta in contenidos_upcoming:
                for partido in extraer_partidos(respuesta):
                    fi = partido["FI"]
                    if fi not in unificados:
                        unificados[fi] = partido
                    else:
                        existente = unificados[fi]
                        for campo, valor in partido.items():
                            if valor and not existente.get(campo):
                                existente[campo] = valor

            if not unificados and contenido_upcoming:
                for partido in extraer_partidos(contenido_upcoming):
                    unificados[partido["FI"]] = partido

            # [6] Filtrar: solo NO iniciados (y hoy/mañana si corresponde)
            sin_fecha = [p_ for p_ in unificados.values()
                         if not inicio_utc(p_.get("BC"))]
            partidos = [p_ for p_ in unificados.values()
                        if no_ha_comenzado(p_)
                        and (not SOLO_HOY_Y_MANANA or es_hoy_o_manana(p_))]

            print(f"Recuperados: {len(unificados)}")
            print(f"Sin fecha BC (excluidos): {len(sin_fecha)}")
            print(f"Pendientes a procesar: {len(partidos)}")

            if not partidos:
                print("[ERROR] No hay partidos pendientes para procesar.")
                return

            # [7] Primera pasada
            print("\n" + "=" * 65)
            print("EXTRACCION DE RESULTADO FINAL - PASADA 1")
            print("=" * 65)

            pendientes = []
            for i, partido in enumerate(partidos, 1):
                print(f"\n[{i}/{len(partidos)}] FI={partido['FI']} "
                      f"({partido.get('Partido')})")

                datos, motivo = procesar_partido(
                    pagina, partido, timeout=TIMEOUT_PARTIDO
                )

                if datos:
                    partidos_json_final.append(datos)
                    guardar_json(partidos_json_final)  # guardado incremental
                elif motivo != "ya comenzó":
                    pendientes.append(partido)

            # [8] Reintento de fallidos
            if pendientes:
                print("\n" + "=" * 65)
                print(f"REINTENTO DE {len(pendientes)} PARTIDOS FALLIDOS")
                print("=" * 65)

                for partido in pendientes:
                    print(f"\n[REINTENTO] FI={partido['FI']} "
                          f"({partido.get('Partido')})")

                    datos, motivo = procesar_partido(
                        pagina, partido, timeout=TIMEOUT_REINTENTO
                    )

                    if datos:
                        partidos_json_final.append(datos)
                        guardar_json(partidos_json_final)
                    elif motivo != "ya comenzó":
                        partidos_fallidos.append({
                            "FI": partido["FI"],
                            "partido": partido.get("Partido"),
                            "motivo": motivo,
                        })

            # [9] Resumen
            total = time.monotonic() - inicio_global
            print("\nPROCESO TERMINADO")
            print("-" * 65)
            print(f"Procesados correctamente: {len(partidos_json_final)}")
            print(f"Fallidos definitivos: {len(partidos_fallidos)}")
            for f in partidos_fallidos:
                print(f"   - FI={f['FI']} | {f['partido']} | {f['motivo']}")
            print(f"JSON: {ARCHIVO_JSON_SALIDA.resolve()}")
            print(f"⏱️ Tiempo total: {int(total // 60)}m {int(total % 60)}s")

        finally:
            # Guardar lo que haya, incluso si algo falló
            if partidos_json_final:
                try:
                    guardar_json(partidos_json_final)
                except Exception as error:
                    print("[ERROR] No se pudo guardar el JSON:", repr(error))
            contexto.close()


if __name__ == "__main__":
    main()
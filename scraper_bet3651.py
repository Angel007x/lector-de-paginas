import os
import re
import json
import math
import time
import itertools
import unicodedata
from pathlib import Path
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo  # En Windows: pip install tzdata

from playwright.sync_api import sync_playwright
from dotenv import load_dotenv

# ==================================================
# CONFIGURACION
# ==================================================

URL_INICIO = "https://www.bet365.pe/#/HO/"
URL_1X2 = "https://www.bet365.pe/#/AC/B1/C1/D1002/G40/J99/Q1/F%5E2002/"
URL_DOBLE = "https://www.bet365.pe/#/AC/B1/C1/D1002/G10114/J99/Q1/F%5E2002/"

# 2ª fuente de partidos (otra lista de bet365 con el mismo mercado 1X2)
URL_1X2_2 = "https://www.bet365.pe/#/AC/B1/C1/D1002/G40/J99/I1/Q1/F%5E24/"
URL_DOBLE_2 = "https://www.bet365.pe/#/AC/B1/C1/D1002/G10114/J99/I1/Q1/F%5E24/"

# Cada fuente = (URL del 1X2, URL de la doble oportunidad).
# Se leen una tras otra usando SIEMPRE solo 2 pestañas.
FUENTES = [
    (URL_1X2, URL_DOBLE),
    (URL_1X2_2, URL_DOBLE_2),
]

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

TIEMPO_UPCOMING = 3

# BC viene normalmente en UTC. Si al comparar con un partido conocido
# ves que está en hora local, cambia a: ZoneInfo("America/Lima")
BC_ZONA = timezone.utc
ZONA_LOCAL = ZoneInfo("America/Lima")
SOLO_HOY_Y_MANANA = True   # además de "no iniciado"

# Competiciones plegadas ("ranuras"): bet365 muestra algunas abiertas y otras
# cerradas (England League 1, Spain La Liga...). Primero se lee lo que ya se
# ve y luego se abre cada ranura cerrada, se leen sus partidos y se pasa a
# la siguiente. Si al abrir una sale la pantalla en blanco, se recarga y se
# sigue con la siguiente.
ABRIR_RANURAS = True
MAX_RANURAS_POR_LISTA = 80   # tope por lista (para no tardar de más)
ESPERA_RANURA = 2            # máx. segundos esperando que una ranura muestre partidos
ESPERA_BLANCO = 2            # segundos máximos con la pantalla en blanco
MAX_INTENTOS_RANURA = 1      # si falla, NO se reintenta: pasa a la siguiente
MAX_RECARGAS_RANURAS = 15    # seguridad contra bucles de recargas

INFO_RANURAS = []            # resumen para el diagnóstico final

# ==================================================
# VARIABLES DE CAPTURA (API, solo para recuperar FI y fecha BC)
# ==================================================

contenido_upcoming = None
contenidos_upcoming = []

REGEX_CAMPOS = re.compile(r"(?:^|;)([A-Z0-9]+)=([^;|]*)")


# ==================================================
# UTILIDADES: FECHAS
# ==================================================

def inicio_utc(bc):
    if not re.fullmatch(r"\d{14}", bc or ""):
        return None
    dt = datetime.strptime(bc, "%Y%m%d%H%M%S").replace(tzinfo=BC_ZONA)
    return dt.astimezone(timezone.utc)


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


def marcas(t):
    """Etiquetas que cambian la identidad del equipo (U19, femenino...)."""
    n = normalizar(t)
    m = set(re.findall(r"\bu ?(1[4-9]|2[0-4])\b", n))
    m |= {"w" for _ in re.findall(r"\b(women|femenino|ladies)\b|\bw$", n)}
    m |= {"res" for _ in re.findall(
        r"\b(reserves?|reservas?|juvenil|youth|academy|primavera)\b", n)}
    m |= {"b-" + x for x in re.findall(r"\b(ii|iii|b|c)$", n)}
    return m


def equipos_coinciden(esperado, visto):
    # "Man City" y "Man City U19" NO son el mismo equipo
    if marcas(esperado) != marcas(visto):
        return False
    a, b = tokens(esperado), tokens(visto)
    if a & b:
        return True
    return any(x.startswith(y) or y.startswith(x) for x in a for y in b)


# ==================================================
# ESCUCHAR RESPUESTAS DE LA API
# ==================================================

def escuchar_respuestas(response):
    global contenido_upcoming

    if "contentapi" not in response.url:
        return

    contenido = ""
    try:
        if response.status == 200:
            contenido = response.text()
    except Exception:
        return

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
# ESPERAS / COOKIES / DIAGNOSTICO
# ==================================================

def esperar_respuesta(pagina, timeout=5):
    inicio = time.monotonic()
    while time.monotonic() - inicio < timeout:
        if contenido_upcoming and len(contenido_upcoming) > 1000:
            return True
        pagina.wait_for_timeout(100)
    return False


def aceptar_cookies(pagina):
    """Cierra el aviso de cookies si aparece (tapa parte de la página)."""
    try:
        boton = pagina.get_by_text(
            re.compile(r"^(Aceptar todas|Accept all)$", re.I)
        ).first
        boton.wait_for(state="visible", timeout=2500)
        boton.click(timeout=2000)
        print("[COOKIES] Aceptadas.")
    except Exception:
        pass


def guardar_diagnostico(pagina, nombre, motivo):
    try:
        CARPETA_DEBUG.mkdir(parents=True, exist_ok=True)
        pagina.screenshot(path=str(CARPETA_DEBUG / f"{nombre}.png"))
        print(f"[DEBUG] {nombre} | motivo={motivo}")
        print(f"[DEBUG] Captura: debug/{nombre}.png")
    except Exception as e:
        print("[DEBUG] No se pudo guardar diagnóstico:", repr(e))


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
# LECTURA DIRECTA DE LA LISTA (DOM)
# ==================================================
# Se lee lo que se ve en pantalla: se baja la página poco a poco y se
# recogen equipo local, visitante, fecha, hora y las 3 cuotas de cada fila.
# Sirve igual para 1X2 (1, X, 2) y para doble oportunidad (1X, 12, X2).
# Se detecta por posición/texto, no por nombres de clase.

MESES = {"ene": 1, "jan": 1, "feb": 2, "mar": 3, "abr": 4, "apr": 4,
         "may": 5, "jun": 6, "jul": 7, "ago": 8, "aug": 8, "sep": 9,
         "set": 9, "oct": 10, "nov": 11, "dic": 12, "dec": 12}

JS_SNAPSHOT = r"""
() => {
  const vw = innerWidth, vh = innerHeight;
  const oddRe = /^\d+\.\d{2,3}$|^\d+\/\d+$/;   // 1.04, 5.00 y también 1.073, 1.061
  const timeRe = /^\d{1,2}:\d{2}$/;
  const dateRe = /^(lun|mar|mi[eé]|jue|vie|s[aá]b|dom|mon|tue|wed|thu|fri|sat|sun)\w*\.?\s+\d{1,2}\s+\S{3,}$/i;
  const junkRe = /^[\d\s»›>:.,+\-]+$/;
  const statRe = /^(estad[ií]sticas|statistics|stats)$/i;
  // Etiqueta de hora con día, ej. "Mar 15:00" (aparece cuando no hay fila de fecha)
  const diaHoraRe = /^(lun|mar|mi[eé]|jue|vie|s[aá]b|dom|mon|tue|wed|thu|fri|sat|sun)\w*\.?\s+\d{1,2}:\d{2}$/i;

  // Borde derecho de la barra lateral (para ignorarla)
  let sbr = vw * 0.2;
  const pop = [...document.querySelectorAll('body *')].find(e =>
    e.children.length === 0 &&
    /^(populares|popular)$/i.test((e.innerText || '').trim()));
  if (pop) {
    let n = pop;
    while (n.parentElement &&
           n.parentElement.getBoundingClientRect().width < vw * 0.35) {
      n = n.parentElement;
    }
    sbr = n.getBoundingClientRect().right;
  }

  const leaves = [];
  for (const e of document.querySelectorAll('body *')) {
    if (e.children.length) continue;
    const t = (e.innerText || '').trim();
    if (!t || t.length > 60) continue;
    const r = e.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0 || r.bottom < 0 || r.top > vh) continue;
    if (r.left < sbr) continue;
    const cy = r.top + r.height / 2;
    if (cy < 80) continue;               // cabecera fija
    leaves.push({t, x: r.left, r: r.right, cy});
  }

  let pos = window.scrollY;
  for (const e of document.querySelectorAll('body *')) {
    if (e.scrollTop > 0) pos += e.scrollTop;
  }

  const items = [];
  for (const l of leaves) {
    if (dateRe.test(l.t)) items.push({tipo: 'fecha', t: l.t, y: l.cy + pos});
  }

  const odds = leaves.filter(l => oddRe.test(l.t))
                     .sort((a, b) => a.cy - b.cy || a.x - b.x);
  const filas = [];
  for (const o of odds) {
    const f = filas.find(f => Math.abs(f.cy - o.cy) < 12);
    if (f) f.o.push(o); else filas.push({cy: o.cy, o: [o]});
  }

  for (const f of filas) {
    if (f.o.length !== 3) continue;
    f.o.sort((a, b) => a.x - b.x);
    const izq = f.o[0].x;
    const cerca = leaves.filter(l =>
      l.r <= izq + 1 && !oddRe.test(l.t) && !dateRe.test(l.t));
    const equipos = cerca
      .filter(l => Math.abs(l.cy - f.cy) <= 48 &&
                   !junkRe.test(l.t) && !statRe.test(l.t) &&
                   !diaHoraRe.test(l.t))
      .sort((a, b) => a.cy - b.cy);
    if (equipos.length < 2) continue;
    const horas = cerca
      .filter(l => (timeRe.test(l.t) || diaHoraRe.test(l.t)) &&
                   Math.abs(l.cy - f.cy) <= 80)
      .sort((a, b) => Math.abs(a.cy - f.cy) - Math.abs(b.cy - f.cy));
    const h0 = horas.length ? horas[0].t : '';
    const mHora = h0.match(/\d{1,2}:\d{2}/);
    const mDia = h0.match(diaHoraRe);
    items.push({
      tipo: 'fila', y: f.cy + pos,
      local: equipos[0].t, visitante: equipos[1].t,
      hora: mHora ? mHora[0] : '',
      dia: mDia ? mDia[1] : '',
      odds: f.o.map(o => o.t)
    });
  }

  // Competición: el texto justo encima de una fila de fecha ("Brasil - Serie A",
  // "Champions League"...). Solo se acepta si entre el título y la fecha no hay
  // cuotas, horas ni "Estadísticas" (así no se confunde con un equipo).
  const bloqueadores = leaves.filter(l =>
    oddRe.test(l.t) || timeRe.test(l.t) || statRe.test(l.t) ||
    diaHoraRe.test(l.t));
  for (const d of leaves.filter(l => dateRe.test(l.t))) {
    const arriba = leaves
      .filter(l => l.cy < d.cy - 12 && l.cy > d.cy - 110 && l.x <= d.x + 10 &&
                   !dateRe.test(l.t) && !oddRe.test(l.t) && !timeRe.test(l.t) &&
                   !diaHoraRe.test(l.t) && !junkRe.test(l.t) && !statRe.test(l.t))
      .sort((a, b) => b.cy - a.cy);
    const cand = arriba[0];
    if (!cand) continue;
    if (bloqueadores.some(b => b.cy > cand.cy && b.cy < d.cy)) continue;
    items.push({tipo: 'comp', t: cand.t, y: cand.cy + pos});
  }

  items.sort((a, b) => a.y - b.y);
  return {sbr, vw, vh, pos, items};
}
"""

JS_ARRIBA = r"""
() => {
  window.scrollTo(0, 0);
  for (const e of document.querySelectorAll('body *')) {
    if (e.scrollTop > 0) e.scrollTop = 0;
  }
}
"""


def parsear_fecha(texto, hora=""):
    """'Sáb 21 nov' + '15:30' -> datetime en hora de Lima (o None)."""
    m = re.search(r"(\d{1,2})\s+([^\W\d_]{3})", texto or "")
    if not m:
        return None
    mes = MESES.get(normalizar(m.group(2)).strip()[:3])
    if not mes:
        return None
    ahora = datetime.now(ZONA_LOCAL)
    h = mi = 0
    mh = re.fullmatch(r"(\d{1,2}):(\d{2})", hora or "")
    if mh:
        h, mi = int(mh.group(1)), int(mh.group(2))
    try:
        dt = datetime(ahora.year, mes, int(m.group(1)), h, mi,
                      tzinfo=ZONA_LOCAL)
    except ValueError:
        return None
    if dt < ahora - timedelta(days=180):
        dt = dt.replace(year=ahora.year + 1)
    return dt


# Vueltas seguidas SIN novedades (ni se mueve la página ni salen filas nuevas)
# antes de dar la lista por terminada. Es solo un respaldo: normalmente la
# lectura termina antes porque se detecta el footer de bet365.
MAX_ESTANCADO = 6


DIAS_SEMANA = {"lun": 0, "mon": 0, "mar": 1, "tue": 1, "mie": 2, "wed": 2,
               "jue": 3, "thu": 3, "vie": 4, "fri": 4, "sab": 5, "sat": 5,
               "dom": 6, "sun": 6}


def parsear_dia_hora(dia, hora):
    """'Mar' + '15:00' -> el próximo martes (o hoy) a las 15:00, hora de Lima."""
    k = DIAS_SEMANA.get(normalizar(dia).strip()[:3])
    mh = re.fullmatch(r"(\d{1,2}):(\d{2})", hora or "")
    if k is None or not mh:
        return None

    ahora = datetime.now(ZONA_LOCAL)
    for delta in range(7):
        d = (ahora + timedelta(days=delta)).date()
        if d.weekday() == k:
            return datetime(d.year, d.month, d.day,
                            int(mh.group(1)), int(mh.group(2)),
                            tzinfo=ZONA_LOCAL)
    return None


# ==================================================
# DETECCION DE FOOTER (FIN DE LISTA) Y PANTALLA EN BLANCO
# ==================================================

# Pantalla en blanco que a veces sale al abrir una ranura
# ("Midweek" + pestañas Top Leagues / United Kingdom / ... sin partidos).
# Se considera blanco si se ven varias pestañas típicas y NO hay ninguna
# cuota ni fila de fecha debajo de la cabecera.
JS_BLANCO = r"""
() => {
  const oddRe = /^\d+\.\d{2,3}$|^\d+\/\d+$/;
  const dateRe = /^(lun|mar|mi[eé]|jue|vie|s[aá]b|dom|mon|tue|wed|thu|fri|sat|sun)\w*\.?\s+\d{1,2}\s+\S{3,}$/i;
  const marcas = ['Top Leagues', 'United Kingdom', 'UEFA Competitions',
                  'Mejores ligas', 'Full Time Result', 'Double Chance'];
  const ts = new Set();
  let hayCuotas = false;
  for (const e of document.querySelectorAll('body *')) {
    if (e.children.length) continue;
    const r = e.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0 || r.bottom < 0 || r.top > innerHeight) continue;
    const st = getComputedStyle(e);
    if (st.visibility === 'hidden' || st.display === 'none') continue;
    const t = (e.innerText || '').trim();
    ts.add(t);
    if (r.top > 150 && (oddRe.test(t) || dateRe.test(t))) hayCuotas = true;
  }
  const pestanas = marcas.filter(t => ts.has(t)).length >= 2;
  return pestanas && !hayCuotas;
}
"""

# Footer de bet365 visible = la lista ya terminó
JS_FIN = r"""
() => {
  const re = /hora del servidor|server time|todos los derechos reservados|all rights reserved/i;
  for (const e of document.querySelectorAll('body *')) {
    if (e.children.length) continue;
    const t = (e.innerText || '').trim();
    if (!t || t.length > 80 || !re.test(t)) continue;
    const r = e.getBoundingClientRect();
    if (r.width > 0 && r.height > 0 && r.top < innerHeight && r.bottom > 0)
      return true;
  }
  return false;
}
"""


def al_final(pagina):
    """True si el footer de bet365 está visible (la lista ya terminó)."""
    try:
        return bool(pagina.evaluate(JS_FIN))
    except Exception:
        return False


def hay_blanco(pagina):
    try:
        return bool(pagina.evaluate(JS_BLANCO))
    except Exception:
        return False


def blanco_persistente(pagina, seg=ESPERA_BLANCO):
    """True si la pantalla en blanco sigue igual tras 'seg' segundos."""
    if not hay_blanco(pagina):
        return False
    fin = time.monotonic() + seg
    while time.monotonic() < fin:
        pagina.wait_for_timeout(250)
        if not hay_blanco(pagina):
            return False
    return True


def raspar_lista_actual(pagina, nombre=""):
    """Baja la lista de arriba a abajo y devuelve los partidos con cuotas."""
    filas = {}
    fechas = {}
    comps = {}
    pos_anterior = None
    n_anterior = 0
    estancado = 0
    fin_vistas = 0
    vueltas = 0

    for vueltas in range(1, 1501):
        datos = pagina.evaluate(JS_SNAPSHOT)

        for it in datos["items"]:
            if it["tipo"] == "fecha":
                fechas[round(it["y"] / 5)] = (it["y"], it["t"])
            elif it["tipo"] == "comp":
                comps[round(it["y"] / 5)] = (it["y"], it["t"])
            else:
                clave = (normalizar(it["local"]), normalizar(it["visitante"]))
                if clave not in filas:
                    filas[clave] = it
                elif not filas[clave]["hora"] and it["hora"]:
                    # la fila estaba cortada abajo la 1ª vez: quedarse con
                    # la captura completa (con hora)
                    filas[clave] = it

        # Footer visible 2 vueltas seguidas = fin de la lista
        if al_final(pagina):
            fin_vistas += 1
            if fin_vistas >= 2:
                break
        else:
            fin_vistas = 0

        sin_novedad = (datos["pos"] == pos_anterior
                       and len(filas) == n_anterior)
        estancado = estancado + 1 if sin_novedad else 0
        if estancado >= MAX_ESTANCADO:
            break
        pos_anterior = datos["pos"]
        n_anterior = len(filas)

        pagina.mouse.move(datos["sbr"] + (datos["vw"] - datos["sbr"]) / 2,
                          datos["vh"] / 2)

        # Si se atasca, subir un poco y volver a bajar fuerza la carga
        if estancado and estancado % 4 == 0:
            pagina.mouse.wheel(0, -500)
            pagina.wait_for_timeout(500)

        pagina.mouse.wheel(0, 600)
        pagina.wait_for_timeout(900 if estancado else 350)

    cab_fechas = sorted(fechas.values())
    cab_comps = sorted(comps.values())
    resultado = []

    for it in sorted(filas.values(), key=lambda f: f["y"]):
        fecha = ""
        for y, texto in cab_fechas:
            if y < it["y"]:
                fecha = texto
            else:
                break

        comp = ""
        for y, texto in cab_comps:
            if y < it["y"]:
                comp = texto
            else:
                break

        resultado.append({
            "local": it["local"], "visitante": it["visitante"],
            "fecha_texto": fecha, "hora": it["hora"], "odds": it["odds"],
            "dia": it.get("dia", ""),
            "competicion": comp,
        })

    # Resumen para ver dónde terminó la lectura
    print(f"[SCROLL] {nombre}: {len(resultado)} partidos en {vueltas} vueltas")
    if resultado:
        ult = resultado[-1]
        print(f"[SCROLL] Última fila leída: {ult['local']} v {ult['visitante']}"
              f" ({ult['competicion'] or 'sin competición'})")

        conteo = {}
        for r in resultado:
            conteo[r["competicion"] or "(sin competición)"] = \
                conteo.get(r["competicion"] or "(sin competición)", 0) + 1
        for nombre_comp, n in conteo.items():
            print(f"   {nombre_comp}: {n}")

        vacias = {t for _, t in cab_comps} - set(conteo)
        if vacias:
            print(f"[AVISO] Competiciones SIN partidos leídos "
                  f"(¿colapsadas?): {sorted(vacias)}")

    return resultado


# ==================================================
# RANURAS: COMPETICIONES PLEGADAS (ACORDEONES)
# ==================================================

# Devuelve los títulos de competición visibles y si están cerrados.
# Un título es el texto más pegado al borde izquierdo de la lista; está
# ABIERTO si justo debajo viene una fila de fecha ("Mar 24 nov"), y CERRADO
# si lo siguiente es otro título.
JS_RANURAS = r"""
() => {
  const vw = innerWidth, vh = innerHeight;
  const oddRe = /^\d+\.\d{2,3}$|^\d+\/\d+$/;
  const timeRe = /^\d{1,2}:\d{2}$/;
  const dateRe = /^(lun|mar|mi[eé]|jue|vie|s[aá]b|dom|mon|tue|wed|thu|fri|sat|sun)\w*\.?\s+\d{1,2}\s+\S{3,}$/i;
  const diaHoraRe = /^(lun|mar|mi[eé]|jue|vie|s[aá]b|dom|mon|tue|wed|thu|fri|sat|sun)\w*\.?\s+\d{1,2}:\d{2}$/i;
  const junkRe = /^[\d\s»›>:.,+\-]+$/;
  const statRe = /^(estad[ií]sticas|statistics|stats)$/i;

  let sbr = vw * 0.2;
  const pop = [...document.querySelectorAll('body *')].find(e =>
    e.children.length === 0 &&
    /^(populares|popular)$/i.test((e.innerText || '').trim()));
  if (pop) {
    let n = pop;
    while (n.parentElement &&
           n.parentElement.getBoundingClientRect().width < vw * 0.35) {
      n = n.parentElement;
    }
    sbr = n.getBoundingClientRect().right;
  }

  const leaves = [];
  for (const e of document.querySelectorAll('body *')) {
    if (e.children.length) continue;
    const t = (e.innerText || '').trim();
    if (!t || t.length > 60) continue;
    const r = e.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0 || r.bottom < 0 || r.top > vh) continue;
    if (r.left < sbr) continue;
    const cy = r.top + r.height / 2;
    if (cy < 80) continue;
    leaves.push({t, x: r.left, r: r.right, cy});
  }

  let pos = window.scrollY;
  for (const e of document.querySelectorAll('body *')) {
    if (e.scrollTop > 0) pos += e.scrollTop;
  }

  if (!leaves.length) return {sbr, vw, vh, pos, ranuras: []};

  const minX = Math.min(...leaves.map(l => l.x));
  const esTitulo = l =>
    l.t.length >= 3 && l.t.length <= 45 && /[A-Za-zÀ-ÿ]/.test(l.t) &&
    !dateRe.test(l.t) && !timeRe.test(l.t) && !diaHoraRe.test(l.t) &&
    !oddRe.test(l.t) && !junkRe.test(l.t) && !statRe.test(l.t);

  const cand = leaves.filter(l => esTitulo(l) && l.x <= minX + 3)
                     .sort((a, b) => a.cy - b.cy);

  const ranuras = [];
  for (const c of cand) {
    if (c.cy > vh - 110) continue;       // muy abajo: aún no se ve lo siguiente
    const sig = leaves.filter(l => l.cy > c.cy + 10)
                      .sort((a, b) => a.cy - b.cy || a.x - b.x)[0];
    const abierta = !!(sig && dateRe.test(sig.t));
    ranuras.push({t: c.t, x: (c.x + c.r) / 2, cy: c.cy, y: c.cy + pos,
                  colapsada: !abierta});
  }
  return {sbr, vw, vh, pos, ranuras};
}
"""


def recuperar_lista(pagina, url):
    """Recarga la lista (sale de la pantalla en blanco) y vuelve arriba."""
    print("[RECUPERACION] Recargando la lista...")
    for intento in range(3):
        try:
            if intento == 0:
                pagina.reload(wait_until="domcontentloaded", timeout=30000)
            else:
                pagina.goto("about:blank", wait_until="commit", timeout=10000)
                pagina.goto(url, wait_until="commit", timeout=30000)
        except Exception as error:
            print("[RECUPERACION] Error:", repr(error))
        aceptar_cookies(pagina)
        if esperar_filas(pagina, 12):
            break
    try:
        pagina.evaluate(JS_ARRIBA)
    except Exception:
        pass
    pagina.wait_for_timeout(500)


def leer_ranura(pagina, titulo, y_cabecera):
    """Lee los partidos de la ranura recién abierta, desde su título hasta
    el título de la siguiente competición.
    Devuelve (partidos, hubo_blanco)."""
    filas = {}
    fechas = {}
    pos_anterior = None
    n_anterior = 0
    estancado = 0
    fin_vistas = 0
    blanco = False

    for _ in range(150):
        # Pantalla en blanco: salir al instante (se aprovecha lo ya leído)
        if hay_blanco(pagina):
            blanco = True
            break

        snap = pagina.evaluate(JS_SNAPSHOT)
        info = pagina.evaluate(JS_RANURAS)

        siguientes = [r["y"] for r in info["ranuras"]
                      if r["y"] > y_cabecera + 20]
        limite = min(siguientes) if siguientes else None

        for it in snap["items"]:
            if it["y"] <= y_cabecera:
                continue
            if limite is not None and it["y"] >= limite:
                continue
            if it["tipo"] == "fecha":
                fechas[round(it["y"] / 5)] = (it["y"], it["t"])
            elif it["tipo"] == "fila":
                clave = (normalizar(it["local"]), normalizar(it["visitante"]))
                if clave not in filas:
                    filas[clave] = it
                elif not filas[clave]["hora"] and it["hora"]:
                    filas[clave] = it

        if limite is not None:
            break                      # ya se ve la siguiente competición

        # Footer visible 2 vueltas seguidas = fin de la lista
        if al_final(pagina):
            fin_vistas += 1
            if fin_vistas >= 2:
                break
        else:
            fin_vistas = 0

        sin_novedad = (snap["pos"] == pos_anterior
                       and len(filas) == n_anterior)
        estancado = estancado + 1 if sin_novedad else 0
        if estancado >= 4:
            break
        pos_anterior = snap["pos"]
        n_anterior = len(filas)

        pagina.mouse.move(snap["sbr"] + (snap["vw"] - snap["sbr"]) / 2,
                          snap["vh"] / 2)
        pagina.mouse.wheel(0, 500)
        pagina.wait_for_timeout(700 if estancado else 350)

    cab = sorted(fechas.values())
    partidos = []
    for it in sorted(filas.values(), key=lambda f: f["y"]):
        fecha = ""
        for y, texto in cab:
            if y < it["y"]:
                fecha = texto
            else:
                break
        partidos.append({
            "local": it["local"], "visitante": it["visitante"],
            "fecha_texto": fecha, "hora": it["hora"], "odds": it["odds"],
            "dia": it.get("dia", ""), "competicion": titulo,
        })
    return partidos, blanco


def abrir_y_leer_ranura(pagina, ranura):
    """Devuelve (estado, partidos): "ok" | "blanco" | "sin_contenido".
    Máximo ESPERA_RANURA (2 s) esperando que la ranura muestre partidos."""
    titulo = ranura["t"]
    y_cab = ranura["y"]

    pagina.mouse.move(ranura["x"], ranura["cy"])
    pagina.mouse.click(ranura["x"], ranura["cy"])

    fin = time.monotonic() + ESPERA_RANURA
    while time.monotonic() < fin:
        pagina.wait_for_timeout(150)

        # Blanco detectado: salto de inmediato, sin esperar más
        if hay_blanco(pagina):
            print(f"[RANURA] {titulo}: pantalla en blanco, la salto")
            return "blanco", []

        try:
            info = pagina.evaluate(JS_RANURAS)
        except Exception:
            continue

        # ¿el título que estaba en esa posición ya está abierto?
        # (no se compara el texto: al abrirse puede cambiar de idioma)
        for r in info["ranuras"]:
            if abs(r["y"] - y_cab) <= 12 and not r["colapsada"]:
                partidos, blanco = leer_ranura(pagina, titulo, y_cab)
                return ("blanco" if blanco else "ok"), partidos

    # Pasaron ESPERA_RANURA s y no se abrió nada: se trata como blanco
    # (hay que recargar porque la lista ya no está visible)
    print(f"[RANURA] {titulo}: nada tras {ESPERA_RANURA}s, la salto")
    return "blanco", []


def abrir_ranuras(pagina, nombre, vistos):
    """Fase 2: recorre la lista de arriba a abajo; cada competición cerrada
    se abre, se leen sus partidos y se pasa a la siguiente. Si una falla se
    recarga la página y se continúa. Devuelve solo los partidos NUEVOS."""
    url = pagina.url
    nuevos_partidos = []
    claves = set(vistos)
    abiertas_ok = set()          # títulos ya intentados (no se repiten tras recargar)
    intentos = {}
    abiertas = vacias = fallidas = 0
    pos_anterior = None
    estancado = 0
    recargas = 0

    print(f"\n[RANURAS] {nombre}: abriendo competiciones cerradas...")
    try:
        pagina.evaluate(JS_ARRIBA)
    except Exception:
        pass
    pagina.wait_for_timeout(500)

    for _ in range(800):
        # Blanco en cualquier momento (no solo tras un clic)
        if hay_blanco(pagina):
            recargas += 1
            if recargas > MAX_RECARGAS_RANURAS:
                print("[RANURAS] Demasiadas recargas, termino la fase.")
                break
            recuperar_lista(pagina, url)
            pos_anterior = None
            estancado = 0
            continue

        try:
            info = pagina.evaluate(JS_RANURAS)
        except Exception:
            pagina.wait_for_timeout(500)
            continue

        pendientes = [
            r for r in info["ranuras"]
            if r["colapsada"]
            and normalizar(r["t"]).strip() not in abiertas_ok
            and intentos.get(normalizar(r["t"]).strip(), 0) < MAX_INTENTOS_RANURA
        ]

        if pendientes and (abiertas + fallidas) < MAX_RANURAS_POR_LISTA:
            r = pendientes[0]
            k = normalizar(r["t"]).strip()
            intentos[k] = intentos.get(k, 0) + 1

            estado, partidos = abrir_y_leer_ranura(pagina, r)
            abiertas_ok.add(k)            # leída o fallida: no se repite

            if estado == "sin_contenido":
                vacias += 1
                continue

            nuevos = 0
            for p_ in partidos:           # se aprovecha lo leído aunque haya blanco
                c = (normalizar(p_["local"]), normalizar(p_["visitante"]))
                if c not in claves:
                    claves.add(c)
                    nuevos_partidos.append(p_)
                    nuevos += 1
            print(f"[RANURA] {r['t']}: {len(partidos)} partidos "
                  f"({nuevos} nuevos)")

            if estado == "ok":
                abiertas += 1
                if not partidos:
                    vacias += 1
            else:                          # "blanco": recargar y seguir
                fallidas += 1
                recargas += 1
                if recargas > MAX_RECARGAS_RANURAS:
                    print("[RANURAS] Demasiadas recargas, termino la fase.")
                    break
                recuperar_lista(pagina, url)
                pos_anterior = None
                estancado = 0
            continue

        # Nada pendiente a la vista: si se ve el footer, ya terminó
        if al_final(pagina):
            break

        sin_novedad = info["pos"] == pos_anterior
        estancado = estancado + 1 if sin_novedad else 0
        if estancado >= 5:
            break
        pos_anterior = info["pos"]

        pagina.mouse.move(info["sbr"] + (info["vw"] - info["sbr"]) / 2,
                          info["vh"] / 2)
        pagina.mouse.wheel(0, 550)
        pagina.wait_for_timeout(700 if estancado else 350)

    sin_abrir = sorted(k for k, n in intentos.items() if k not in abiertas_ok)
    resumen = (f"{nombre}: ranuras abiertas {abiertas} (vacías {vacias}), "
               f"fallidas {fallidas}, recargas {recargas}, "
               f"partidos nuevos {len(nuevos_partidos)}")
    if sin_abrir:
        resumen += f" | NO se pudieron abrir: {sin_abrir}"
    INFO_RANURAS.append(resumen)
    print(f"[RANURAS] {resumen}")

    return nuevos_partidos


# ==================================================
# ORDEN DE LAS COLUMNAS DE DOBLE OPORTUNIDAD
# ==================================================
# En bet365 el orden visible es: 1X | X2 | 12 (NO 1X | 12 | X2).
# Se lee de la cabecera de la página; si no se encuentra se usa este.
ORDEN_DC_POR_DEFECTO = ["1X", "X2", "12"]

JS_CABECERA_DC = r"""
() => {
  const etiquetas = ['1X', 'X2', '12'];
  const vis = [...document.querySelectorAll('body *')]
    .filter(e => e.children.length === 0 &&
                 etiquetas.includes((e.innerText || '').trim().toUpperCase()))
    .map(e => {
      const r = e.getBoundingClientRect();
      return {t: e.innerText.trim().toUpperCase(),
              x: r.left + r.width / 2, cy: r.top + r.height / 2,
              w: r.width, h: r.height};
    })
    .filter(o => o.w > 0 && o.h > 0 && o.cy > 0);

  for (const base of vis) {
    const fila = vis.filter(o => Math.abs(o.cy - base.cy) < 8)
                    .sort((a, b) => a.x - b.x);
    const orden = [];
    for (const o of fila) if (!orden.includes(o.t)) orden.push(o.t);
    if (orden.length === 3) return orden;
  }
  return null;
}
"""


def leer_orden_dc(pg):
    """Lee el orden real de las columnas (1X, X2, 12) desde la cabecera."""
    try:
        orden = pg.evaluate(JS_CABECERA_DC)
    except Exception:
        orden = None

    if orden and sorted(orden) == sorted(ORDEN_DC_POR_DEFECTO):
        print(f"[DOBLE] Orden de columnas leído de la página: {orden}")
        return orden

    print(f"[DOBLE] No se leyó la cabecera; uso el orden "
          f"{ORDEN_DC_POR_DEFECTO}")
    return list(ORDEN_DC_POR_DEFECTO)


def verificar_orden_dc(cuotas_1x2, dc):
    """
    Red de seguridad contra cuotas cruzadas. Con las cuotas 1X2 se puede
    calcular cuánto debería valer cada doble oportunidad:
        1X ~ 1/(1/L + 1/E)   12 ~ 1/(1/L + 1/V)   X2 ~ 1/(1/E + 1/V)
    Si el orden recibido encaja claramente peor que otra permutación,
    se corrige y se avisa en consola.
    dc = {"1X": x, "12": y, "X2": z}
    """
    try:
        l, e, v = [float(x) for x in cuotas_1x2]
        actual = {k: float(dc[k]) for k in ("1X", "12", "X2")}
    except (TypeError, ValueError, KeyError):
        return dc

    esperado = {
        "1X": 1 / (1 / l + 1 / e),
        "12": 1 / (1 / l + 1 / v),
        "X2": 1 / (1 / e + 1 / v),
    }

    def error(asig):
        return sum(abs(math.log(asig[k] / esperado[k])) for k in esperado)

    err_actual = error(actual)
    mejor, err_mejor = actual, err_actual

    for perm in itertools.permutations(actual.values()):
        cand = dict(zip(("1X", "12", "X2"), perm))
        err = error(cand)
        if err < err_mejor:
            mejor, err_mejor = cand, err

    if mejor != actual and err_actual > 0.15 and err_mejor < 0.5 * err_actual:
        print(f"[ORDEN] Cuotas DO cruzadas, corrijo: {actual} -> {mejor}")
        return mejor

    return dc


# ==================================================
# DOS PESTAÑAS EN PARALELO: 1X2 + DOBLE OPORTUNIDAD (VARIAS FUENTES)
# ==================================================

def navegar_en_paralelo(pagina, pagina_dc, url_1x2, url_dc, limpiar):
    """Pide las dos URLs casi a la vez (wait_until='commit').
    Si 'limpiar' es True, antes pasa por about:blank para que no se
    confundan las filas de la fuente anterior con las nuevas."""
    if limpiar:
        for pg in (pagina, pagina_dc):
            try:
                pg.goto("about:blank", wait_until="commit", timeout=10000)
            except Exception:
                pass

    for pg, url in ((pagina, url_1x2), (pagina_dc, url_dc)):
        try:
            pg.goto(url, wait_until="commit", timeout=30000)
        except Exception as error:
            print("[AVISO] Navegación:", repr(error))


def esperar_filas(pg, timeout=25):
    """Espera a que se dibuje la lista: filas con 3 cuotas o, si todas las
    competiciones están cerradas, al menos un título de competición."""
    fin = time.monotonic() + timeout
    while time.monotonic() < fin:
        try:
            datos = pg.evaluate(JS_SNAPSHOT)
            if any(it["tipo"] == "fila" for it in datos["items"]):
                return True
            if pg.evaluate(JS_RANURAS)["ranuras"]:
                return True
        except Exception:
            pass
        pg.wait_for_timeout(300)
    return False


def captura_fin(pg, nombre):
    """Foto de la pantalla al terminar de leer la lista (carpeta debug/)."""
    try:
        CARPETA_DEBUG.mkdir(parents=True, exist_ok=True)
        archivo = re.sub(r"[^A-Za-z0-9]+", "_", nombre)
        pg.screenshot(path=str(CARPETA_DEBUG / f"fin_{archivo}.png"))
    except Exception:
        pass


def leer_lista(pg, nombre, es_doble=False):
    """Trae la pestaña al frente, espera las filas (recargando una vez si
    quedó en blanco) y baja la lista completa.
    Devuelve (lista_de_partidos, orden_de_columnas_o_None)."""
    pg.bring_to_front()
    aceptar_cookies(pg)

    ok = esperar_filas(pg)
    if not ok:
        print(f"[{nombre}] Sin filas, recargo la pestaña...")
        try:
            pg.reload(wait_until="domcontentloaded", timeout=30000)
        except Exception as error:
            print(f"[{nombre}] Error recargando:", repr(error))
        aceptar_cookies(pg)
        ok = esperar_filas(pg)

    print(f"[{nombre}] filas visibles: {ok}")
    if not ok:
        guardar_diagnostico(pg, nombre.replace(" ", "_"),
                            "no aparecieron filas con 3 cuotas")
        return [], None

    pg.evaluate(JS_ARRIBA)
    pg.wait_for_timeout(400)
    orden = leer_orden_dc(pg) if es_doble else None
    # Fase 1: lo que ya está a la vista (competiciones abiertas)
    lista = raspar_lista_actual(pg, nombre)
    print(f"[{nombre}] {len(lista)} partidos a la vista")

    # Fase 2: abrir una a una las competiciones cerradas
    if ABRIR_RANURAS:
        vistos = {(normalizar(m["local"]), normalizar(m["visitante"]))
                  for m in lista}
        lista = lista + abrir_ranuras(pg, nombre, vistos)
        print(f"[{nombre}] {len(lista)} partidos en total")

    captura_fin(pg, nombre)
    return lista, orden


# Resumen de lo leído, para imprimirlo al FINAL (así queda en lo que copias)
RESUMEN_FUENTES = []
INFORME = []


def _reg(texto=""):
    print(texto)
    INFORME.append(texto)


def _ultima(lista):
    if not lista:
        return "(ninguna)"
    u = lista[-1]
    return f"{u['local']} v {u['visitante']} [{u.get('competicion') or '-'}]"


def leer_dos_mercados(contexto, pagina):
    """Lee todas las FUENTES (1X2 + doble oportunidad) con solo 2 pestañas,
    junta los partidos sin repetirlos y les asigna su doble oportunidad.
    Los partidos que SOLO aparecen en la lista de doble oportunidad también
    se conservan (con el 1X2 como 'No disponible')."""
    pagina_dc = contexto.new_page()
    pagina_dc.on("response", escuchar_respuestas)

    partidos = {}    # (local, visitante) normalizados -> partido 1X2
    pool_dc = []     # doble oportunidad de TODAS las fuentes

    for n, (url_1x2, url_dc) in enumerate(FUENTES, 1):
        print(f"\n[FUENTE {n}/{len(FUENTES)}]")
        print(f"  1X2   : {url_1x2}")
        print(f"  Doble : {url_dc}")

        navegar_en_paralelo(pagina, pagina_dc, url_1x2, url_dc,
                            limpiar=(n > 1))

        lista_1x2, _ = leer_lista(pagina, f"1X2 fuente {n}")
        lista_dc, orden = leer_lista(pagina_dc, f"Doble fuente {n}",
                                     es_doble=True)
        if not orden:
            orden = list(ORDEN_DC_POR_DEFECTO)

        nuevos = 0
        for m in lista_1x2:
            clave = (normalizar(m["local"]), normalizar(m["visitante"]))
            if clave not in partidos:
                partidos[clave] = m
                nuevos += 1
            elif not partidos[clave]["hora"] and m["hora"]:
                partidos[clave]["hora"] = m["hora"]
                partidos[clave]["fecha_texto"] = m["fecha_texto"]

        for d in lista_dc:
            pool_dc.append({
                "local": d["local"], "visitante": d["visitante"],
                "hora": d["hora"], "fecha_texto": d["fecha_texto"],
                "dia": d.get("dia", ""),
                "competicion": d.get("competicion", ""),
                "odds_dc": dict(zip(orden, d["odds"])),
            })

        comps_1x2 = {}
        for m in lista_1x2:
            c = m.get("competicion") or "(sin competición)"
            comps_1x2[c] = comps_1x2.get(c, 0) + 1
        comps_dc = {}
        for m in lista_dc:
            c = m.get("competicion") or "(sin competición)"
            comps_dc[c] = comps_dc.get(c, 0) + 1

        RESUMEN_FUENTES.append({
            "n": n, "n1x2": len(lista_1x2), "ndc": len(lista_dc),
            "ult1x2": _ultima(lista_1x2), "ultdc": _ultima(lista_dc),
            "comps_1x2": comps_1x2, "comps_dc": comps_dc,
        })

        print(f"[FUENTE {n}] {len(lista_1x2)} leídos, {nuevos} nuevos "
              f"| total {len(partidos)}")

    # Asignar la doble oportunidad a cada partido
    for m in partidos.values():
        m["odds_dc"] = None
        for d in pool_dc:
            if (equipos_coinciden(m["local"], d["local"])
                    and equipos_coinciden(m["visitante"], d["visitante"])):
                m["odds_dc"] = d["odds_dc"]
                if not m["hora"]:
                    m["hora"] = d["hora"]
                if not m["fecha_texto"]:
                    m["fecha_texto"] = d["fecha_texto"]
                if not m.get("dia"):
                    m["dia"] = d.get("dia", "")
                if not m.get("competicion"):
                    m["competicion"] = d.get("competicion", "")
                break

    lista = list(partidos.values())
    sin_dc = sum(1 for m in lista if not m["odds_dc"])
    print(f"\n[FUSION] {len(lista)} partidos | sin doble oportunidad: {sin_dc}")

    informe_cruce(lista, pool_dc)

    # Partidos que están SOLO en la lista de doble oportunidad: se conservan
    solo_dc = {}
    for d in pool_dc:
        if any(equipos_coinciden(m["local"], d["local"])
               and equipos_coinciden(m["visitante"], d["visitante"])
               for m in lista):
            continue
        clave = (normalizar(d["local"]), normalizar(d["visitante"]))
        if clave not in solo_dc:
            solo_dc[clave] = {
                "local": d["local"], "visitante": d["visitante"],
                "fecha_texto": d["fecha_texto"], "hora": d["hora"],
                "dia": d.get("dia", ""),
                "competicion": d.get("competicion", ""),
                "odds": None, "odds_dc": d["odds_dc"], "solo_doble": True,
            }

    if solo_dc:
        _reg(f"Se conservan {len(solo_dc)} partidos solo con doble oportunidad "
             f"(su 1X2 no apareció en las listas de 1X2).")

    return lista + list(solo_dc.values())


def informe_cruce(lista, pool_dc):
    """Corrobora que las listas de 1X2 y de doble oportunidad cuadran."""
    _reg("\n" + "-" * 65)
    _reg("CORROBORACION 1X2 vs DOBLE OPORTUNIDAD")
    _reg("-" * 65)

    sin_dc = [m for m in lista if not m["odds_dc"]]
    if sin_dc:
        _reg(f"Partidos con 1X2 pero SIN doble oportunidad ({len(sin_dc)}):")
        for m in sin_dc:
            _reg(f"   - {m['local']} v {m['visitante']} "
                 f"[{m.get('competicion') or '-'}] ({m['hora'] or '?'})")

    # Doble oportunidad que no encontró su 1X2
    huerfanos = []
    vistos = set()
    for d in pool_dc:
        if any(equipos_coinciden(m["local"], d["local"])
               and equipos_coinciden(m["visitante"], d["visitante"])
               for m in lista):
            continue
        clave = (normalizar(d["local"]), normalizar(d["visitante"]))
        if clave not in vistos:
            vistos.add(clave)
            huerfanos.append(d)
    if huerfanos:
        _reg(f"Doble oportunidad SIN su partido en 1X2 ({len(huerfanos)}):")
        for d in huerfanos:
            _reg(f"   - {d['local']} v {d['visitante']} "
                 f"[{d.get('competicion') or '-'}] ({d['hora'] or '?'})")

    # Horas que no coinciden entre las dos listas
    desfases = []
    for m in lista:
        for d in pool_dc:
            if (equipos_coinciden(m["local"], d["local"])
                    and equipos_coinciden(m["visitante"], d["visitante"])):
                if m["hora"] and d["hora"] and m["hora"] != d["hora"]:
                    desfases.append((m, d))
                break
    if desfases:
        _reg("Partidos cuya hora difiere entre las dos listas:")
        for m, d in desfases:
            _reg(f"   - {m['local']} v {m['visitante']}: "
                 f"1X2={m['hora']} / doble={d['hora']}")

    if not (sin_dc or huerfanos or desfases):
        _reg("Todo cuadra: cada partido tiene su 1X2 y su doble oportunidad.")
    _reg("-" * 65)


def imprimir_diagnostico():
    """Bloque final: qué leyó cada lista y dónde terminó."""
    print("\n" + "=" * 65)
    print("DIAGNOSTICO DE LECTURA  (copia este bloque si falta algo)")
    print("=" * 65)
    for r in RESUMEN_FUENTES:
        print(f"Fuente {r['n']}:")
        print(f"   1X2   -> {r['n1x2']} partidos | última fila: {r['ult1x2']}")
        for c, k in r["comps_1x2"].items():
            print(f"            {c}: {k}")
        print(f"   Doble -> {r['ndc']} partidos | última fila: {r['ultdc']}")
        for c, k in r["comps_dc"].items():
            print(f"            {c}: {k}")
    if INFO_RANURAS:
        print("Ranuras (competiciones cerradas):")
        for linea in INFO_RANURAS:
            print(f"   {linea}")
    for linea in INFORME:
        print(linea)
    print("=" * 65)


# ==================================================
# ARMADO DE RESULTADOS
# ==================================================

def buscar_fi(local, visitante, unificados):
    """Si la API sí trajo el partido, recupera su FI y fecha BC."""
    for p_ in unificados.values():
        eq = re.split(r"\s+v(?:s\.?)?\s+", p_.get("Partido", ""),
                      maxsplit=1, flags=re.IGNORECASE)
        if len(eq) != 2:
            continue
        if (equipos_coinciden(eq[0], local)
                and equipos_coinciden(eq[1], visitante)):
            return p_["FI"], p_.get("BC", "")
    return "", ""


def construir_resultados(encontrados, unificados):
    ahora = datetime.now(ZONA_LOCAL)
    hoy = ahora.date()
    validos = {hoy, hoy + timedelta(days=1)}
    salida = []
    descartados = {"en juego / ya comenzó": 0, "sin hora": 0,
                   "fuera de hoy/mañana": 0, "cuotas": 0}

    def descartar(m, motivo, detalle=""):
        descartados[motivo] += 1
        # "fuera de hoy/mañana" son muchos y es lo esperado: solo se cuentan
        if motivo != "fuera de hoy/mañana":
            print(f"[DESCARTADO] {m['local']} v {m['visitante']} "
                  f"-> {motivo} {detalle}".rstrip())

    for m in encontrados:
        fi, bc = buscar_fi(m["local"], m["visitante"], unificados)

        # 1) Si la API trajo el partido, BC (UTC) manda: es la hora real.
        dt = inicio_utc(bc)
        if dt is not None:
            dt = dt.astimezone(ZONA_LOCAL)
        else:
            # 2) Si no, usar la hora que se ve en pantalla.
            mh = re.fullmatch(r"(\d{1,2}):(\d{2})", m["hora"] or "")
            if not mh:
                descartar(m, "sin hora", f"(hora leída: {m['hora']!r})")
                continue
            if int(mh.group(1)) > 23 or int(mh.group(2)) > 59:
                # '87:58' es el minuto de un partido en juego, no una hora
                descartar(m, "en juego / ya comenzó", f"({m['hora']})")
                continue
            dt = parsear_fecha(m["fecha_texto"], m["hora"])
            if dt is None and m.get("dia"):
                dt = parsear_dia_hora(m["dia"], m["hora"])
            if dt is None:
                descartar(m, "sin hora",
                          f"(fecha leída: {m['fecha_texto']!r}, "
                          f"día: {m.get('dia')!r})")
                continue

        if dt <= ahora:
            descartar(m, "en juego / ya comenzó",
                      f"({dt.strftime('%d/%m %H:%M')})")
            continue
        if SOLO_HOY_Y_MANANA and dt.date() not in validos:
            descartar(m, "fuera de hoy/mañana")
            continue

        # 1X2 (puede faltar si el partido solo está en la lista de doble)
        solo_doble = m.get("odds") is None
        if solo_doble:
            cuotas = [None, None, None]
            resultado = {"cuota_local": None, "cuota_empate": None,
                         "cuota_visitante": None, "estado": "No disponible"}
        else:
            cuotas = [convertir_cuota(o) for o in m["odds"]]
            if len(cuotas) != 3 or any(c is None for c in cuotas):
                descartar(m, "cuotas", f"({m['odds']})")
                continue
            resultado = {"cuota_local": cuotas[0], "cuota_empate": cuotas[1],
                         "cuota_visitante": cuotas[2], "estado": "Disponible"}

        dc = {k: convertir_cuota(v) for k, v in (m.get("odds_dc") or {}).items()}
        if (all(k in dc and dc[k] is not None for k in ("1X", "12", "X2"))):
            if not solo_doble:
                dc = verificar_orden_dc(cuotas, dc)
            doble = {"cuota_1x": dc["1X"], "cuota_12": dc["12"],
                     "cuota_x2": dc["X2"], "estado": "Disponible"}
        else:
            doble = {"cuota_1x": None, "cuota_12": None,
                     "cuota_x2": None, "estado": "No disponible"}

        salida.append({
            "FI": fi,
            "partido": f"{m['local']} v {m['visitante']}",
            "local": m["local"],
            "visitante": m["visitante"],
            "liga": m.get("competicion", ""),
            "fecha": bc,
            "fecha_lima": dt.isoformat(),
            "fecha_texto": m["fecha_texto"],
            "hora": dt.strftime("%H:%M"),
            "resultado_partido": resultado,
            "doble_oportunidad": doble,
        })
        etiqueta = " (SOLO doble oportunidad)" if solo_doble else ""
        print(f"👉 {m['local']} v {m['visitante']} "
              f"[{m.get('competicion') or '-'}] "
              f"({dt.strftime('%d/%m %H:%M')}){etiqueta} -> "
              f"[1: {cuotas[0]} | X: {cuotas[1]} | 2: {cuotas[2]}] "
              f"[1X: {doble['cuota_1x']} | 12: {doble['cuota_12']} | "
              f"X2: {doble['cuota_x2']}]")

    return salida, descartados


# ==================================================
# PROGRAMA PRINCIPAL
# ==================================================

def main():
    global contenido_upcoming, contenidos_upcoming

    print("=" * 65)
    print("BET365 - 1X2 + DOBLE OPORTUNIDAD (2 PESTAÑAS EN PARALELO)")
    print("=" * 65)

    contenido_upcoming = None
    contenidos_upcoming = []
    RESUMEN_FUENTES.clear()
    INFORME.clear()
    INFO_RANURAS.clear()

    inicio_global = time.monotonic()
    partidos_json_final = []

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

            pagina.on("response", escuchar_respuestas)

            # [1] Abrir la página de inicio
            print("\n[1] Abriendo Bet365...")
            try:
                pagina.goto(URL_INICIO, wait_until="domcontentloaded",
                            timeout=60000)
            except Exception as error:
                print("[AVISO]", error)

            aceptar_cookies(pagina)

            # [2] Login (la sesión se comparte con la 2ª pestaña)
            print("\n[2] Iniciando sesión...")
            if not iniciar_sesion_bet365(pagina):
                print("[AVISO] Login no completado. Se continúa igual.")

            esperar_respuesta(pagina, TIEMPO_UPCOMING)

            # [3] y [4] Leer todas las fuentes (1X2 + doble oportunidad)
            print("\n[3] Abriendo 1X2 y Doble oportunidad en paralelo...")
            print("\n" + "=" * 65)
            print("LEYENDO CUOTAS")
            print("=" * 65)
            encontrados = leer_dos_mercados(contexto, pagina)
            print(f"\nPartidos con cuotas leídos: {len(encontrados)}")

            if not encontrados:
                guardar_diagnostico(pagina, "lista",
                                    "no se leyó ningún partido")
                print("[ERROR] No se leyó ningún partido de la lista.")
                return

            # [5] Datos de la API (para recuperar FI y fecha BC si existen)
            unificados = {}
            for respuesta in contenidos_upcoming:
                for partido in extraer_partidos(respuesta):
                    unificados.setdefault(partido["FI"], partido)

            # [6] Filtrar y armar JSON
            print("\n" + "=" * 65)
            print("ARMANDO RESULTADOS")
            print("=" * 65)
            partidos_json_final, descartados = construir_resultados(
                encontrados, unificados
            )
            guardar_json(partidos_json_final)

            # [7] Resumen
            total = time.monotonic() - inicio_global
            print("\nPROCESO TERMINADO")
            print("-" * 65)
            print(f"Guardados: {len(partidos_json_final)}")
            print(f"Descartados: {descartados}")
            print(f"JSON: {ARCHIVO_JSON_SALIDA.resolve()}")
            print(f"⏱️ Tiempo total: {int(total // 60)}m {int(total % 60)}s")

            imprimir_diagnostico()

        finally:
            if partidos_json_final:
                try:
                    guardar_json(partidos_json_final)
                except Exception as error:
                    print("[ERROR] No se pudo guardar el JSON:", repr(error))
            contexto.close()


if __name__ == "__main__":
    main()
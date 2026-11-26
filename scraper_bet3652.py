#!/usr/bin/env python3
"""
Extrae partidos y cuotas (1X2 y Doble Oportunidad) desde el HTML y los une.

Uso:
    python extraer_cuotas.py codigo1_doble.html codigo2_1x2.html
    python extraer_cuotas.py a.html b.html --salida resultados

Requisitos:
    pip install beautifulsoup4 lxml

- Detecta automaticamente si cada bloque es 1X2 (1, X, 2) o Doble Oportunidad
  (1X, X2, 12) leyendo la cabecera, sin importar el orden de los archivos.
- Funciona con nombres en espanol e ingles (Bayern Munchen / Bayern Munich, etc.).
- Cruza por fecha + hora + equipos normalizados (alias + similitud de texto).
"""
import argparse
import csv
import json
import re
import sys
import unicodedata
from datetime import date
from difflib import SequenceMatcher

from bs4 import BeautifulSoup

# --------------------------------------------------------------------------- #
# Configuracion
# --------------------------------------------------------------------------- #
UMBRAL_SIMILITUD = 0.72      # minimo para considerar que dos partidos son el mismo
UMBRAL_VALIDACION = 0.08     # diferencia maxima de probabilidad implicita DC vs 1X2

MESES = {
    "ene": 1, "jan": 1, "feb": 2, "mar": 3, "abr": 4, "apr": 4, "may": 5,
    "jun": 6, "jul": 7, "ago": 8, "aug": 8, "sep": 9, "set": 9, "oct": 10,
    "nov": 11, "dic": 12, "dec": 12,
}

# Alias en cualquier idioma -> forma canonica (ingles). Se normalizan solos.
ALIAS_RAW = {
    "Bayern München": "Bayern Munich",
    "Bayern de Múnich": "Bayern Munich",
    "Inter de Milán": "Inter Milan",
    "Atlético de Madrid": "Atletico Madrid",
    "Club Brujas": "Club Brugge",
    "Slavia Praga": "Slavia Prague",
    "Sparta de Praga": "Sparta Prague",
    "Marsella": "Marseille",
    "Levski Sofía": "Levski Sofia",
    "CSKA Sofía": "CSKA Sofia",
    "Mónaco": "Monaco",
    "Celta de Vigo": "Celta Vigo",
    "OFI Creta": "OFI Crete",
    "FC Copenhague": "FC Copenhagen",
    "SC Friburgo": "SC Freiburg",
    "Lincoln Red Imps": "Lincoln Red Imps FC",
    "Oporto": "Porto",
    "Nápoles": "Napoli",
    "Colonia": "FC Koln",
    "Estambul Basaksehir": "Istanbul Basaksehir",
    "Zúrich": "FC Zurich",
    "Basilea": "FC Basel",
    "Estrella Roja": "Crvena Zvezda",
    "Sporting de Portugal": "Sporting",
    "Sporting Lisboa": "Sporting",
    "Rapid Viena": "Rapid Vienna",
    "Austria Viena": "Austria Vienna",
    "Dinamo de Zagreb": "Dinamo Zagreb",
    "Maccabi Tel Aviv": "Maccabi Tel Aviv",
    "Manchester United": "Man Utd",
    "Manchester City": "Man City",
    "Nottingham Forest": "Nottm Forest",
    "Paris Saint-Germain": "PSG",
    "Paris Saint Germain": "PSG",
}

PREFIJOS_RUIDO = {"fc", "cf", "sc", "fk", "sk", "afc", "kf", "nk", "ac", "cs", "de", "la", "el"}


# --------------------------------------------------------------------------- #
# Normalizacion
# --------------------------------------------------------------------------- #
def _base(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


ALIAS = {_base(k): _base(v) for k, v in ALIAS_RAW.items()}


def norm(nombre: str) -> str:
    b = _base(nombre)
    return ALIAS.get(b, b)


def clave(nombre: str) -> str:
    """Forma comparable: normalizada y sin prefijos tipo 'fc', 'sc', 'de'."""
    toks = [t for t in norm(nombre).split() if t not in PREFIJOS_RUIDO]
    return " ".join(toks) or norm(nombre)


def similitud(a: str, b: str) -> float:
    ka, kb = clave(a), clave(b)
    if ka == kb:
        return 1.0
    r = SequenceMatcher(None, ka, kb).ratio()
    ta, tb = set(ka.split()), set(kb.split())
    if ta and tb:
        jac = len(ta & tb) / len(ta | tb)
        r = max(r, jac)
        # un nombre contenido en el otro (p. ej. "Lincoln Red Imps" / "... FC")
        if ta <= tb or tb <= ta:
            r = max(r, 0.9)
    return r


# --------------------------------------------------------------------------- #
# Parseo del HTML
# --------------------------------------------------------------------------- #
def parse_fecha(texto: str, anio_ref: int):
    m = re.search(r"(\d{1,2})\s+([A-Za-z]+)", texto)
    if not m:
        return None
    mes = MESES.get(m.group(2)[:3].lower())
    if not mes:
        return None
    hoy = date.today()
    anio = anio_ref
    # si estamos a fin de ano y el partido es de enero/febrero, es del ano siguiente
    if anio_ref == hoy.year and hoy.month >= 10 and mes <= 3:
        anio += 1
    return f"{anio:04d}-{mes:02d}-{int(m.group(1)):02d}"


def leer_cuota(slot):
    """Lee la cuota de una ranura. None si esta vacia o suspendida."""
    sp = slot.select_one(".rgl-f8e95e")
    if sp is None:
        return None
    valor = sp.get("data-content") or sp.get_text(strip=True)
    try:
        return float(str(valor).replace(",", "."))
    except ValueError:
        return None


def detectar_modo(cabecera) -> str:
    """'dc' si la cabecera es 1X / X2 / 12, '1x2' si es 1 / X / 2."""
    textos = [s.get_text(strip=True).upper() for s in cabecera.select(".rrc-8a8 span")]
    if any(t in ("1X", "X2", "12") for t in textos):
        return "dc"
    return "1x2"


def parse_html(html: str, anio: int):
    try:
        soup = BeautifulSoup(html, "lxml")
    except Exception:
        soup = BeautifulSoup(html, "html.parser")

    partidos = []
    liga = fecha = None
    modo = "1x2"

    # Un unico recorrido en orden de documento: liga -> cabecera de fecha -> partido
    for el in soup.select(".rrc-59, .rrc-4b5, .rrc-d07"):
        cls = el.get("class", [])
        if "rrc-59" in cls:
            liga = el.get_text(strip=True)
        elif "rrc-4b5" in cls:
            f = el.select_one(".ccu-a42f35")
            if f:
                fecha = parse_fecha(f.get_text(), anio)
            modo = detectar_modo(el)
        else:  # rrc-d07 = un partido
            equipos = [e.get_text(strip=True) for e in el.select(".ycl-4e3329")]
            if len(equipos) != 2:
                continue
            cuotas = [leer_cuota(s) for s in el.select(".rrc-5")][:3]
            cuotas += [None] * (3 - len(cuotas))
            t = el.select_one(".ycl-0eff40")
            hora = None
            if t:
                m = re.search(r"\d{1,2}:\d{2}", t.get_text())
                hora = m.group(0) if m else None
            partidos.append({
                "liga": liga, "fecha": fecha, "hora": hora,
                "local": equipos[0], "visitante": equipos[1],
                "cuotas": cuotas, "modo": modo,
            })
    return partidos


# --------------------------------------------------------------------------- #
# Union 1X2 + Doble Oportunidad
# --------------------------------------------------------------------------- #
def unir(p_1x2, p_dc):
    candidatos = []
    for i, a in enumerate(p_1x2):
        for j, b in enumerate(p_dc):
            if a["fecha"] and b["fecha"] and a["fecha"] != b["fecha"]:
                continue
            if a["hora"] and b["hora"] and a["hora"] != b["hora"]:
                continue
            s = (similitud(a["local"], b["local"]) + similitud(a["visitante"], b["visitante"])) / 2
            if s >= UMBRAL_SIMILITUD:
                candidatos.append((s, i, j))

    # Emparejamiento global: primero los mejores
    candidatos.sort(reverse=True)
    usados_a, usados_b, pares = set(), set(), []
    for s, i, j in candidatos:
        if i in usados_a or j in usados_b:
            continue
        usados_a.add(i)
        usados_b.add(j)
        pares.append((i, j, s))

    resultado = []
    for i, j, s in sorted(pares):
        a, b = p_1x2[i], p_dc[j]
        fila = {
            "liga": a["liga"], "fecha": a["fecha"], "hora": a["hora"] or b["hora"],
            "local": a["local"], "visitante": a["visitante"],
            "local_dc": b["local"], "visitante_dc": b["visitante"],
            "1": a["cuotas"][0], "X": a["cuotas"][1], "2": a["cuotas"][2],
            "1X": b["cuotas"][0], "X2": b["cuotas"][1], "12": b["cuotas"][2],
            "similitud": round(s, 3),
        }
        fila["alertas"] = validar(fila)
        resultado.append(fila)

    sin_par_1x2 = [p for k, p in enumerate(p_1x2) if k not in usados_a]
    sin_par_dc = [p for k, p in enumerate(p_dc) if k not in usados_b]
    return resultado, sin_par_1x2, sin_par_dc


def validar(f):
    """Compara la doble oportunidad leida con la derivada del 1X2."""
    alertas = []
    c1, cx, c2 = f["1"], f["X"], f["2"]
    if None in (c1, cx, c2):
        return ["cuotas 1X2 incompletas"]
    esperadas = {
        "1X": 1 / c1 + 1 / cx,
        "X2": 1 / cx + 1 / c2,
        "12": 1 / c1 + 1 / c2,
    }
    for k, p_der in esperadas.items():
        real = f[k]
        if real is None:
            alertas.append(f"{k} vacia")
            continue
        if abs(1 / real - p_der) > UMBRAL_VALIDACION and p_der < 1.0:
            alertas.append(f"{k} no cuadra con 1X2 ({real} vs ~{1 / p_der:.2f})")
    return alertas


# --------------------------------------------------------------------------- #
# Programa principal
# --------------------------------------------------------------------------- #
def main():
    ap = argparse.ArgumentParser(description="Une cuotas 1X2 y Doble Oportunidad.")
    ap.add_argument("archivos", nargs="+", help="Archivos HTML (cualquier orden)")
    ap.add_argument("--salida", default="partidos", help="Prefijo de archivos de salida")
    ap.add_argument("--anio", type=int, default=date.today().year, help="Ano de los partidos")
    args = ap.parse_args()

    todos = []
    for ruta in args.archivos:
        with open(ruta, encoding="utf-8") as fh:
            ps = parse_html(fh.read(), args.anio)
        n_dc = sum(1 for p in ps if p["modo"] == "dc")
        print(f"{ruta}: {len(ps)} partidos ({n_dc} doble oportunidad, {len(ps) - n_dc} 1X2)")
        todos.extend(ps)

    p_1x2 = [p for p in todos if p["modo"] == "1x2"]
    p_dc = [p for p in todos if p["modo"] == "dc"]
    if not p_1x2 or not p_dc:
        sys.exit("No se encontraron ambos tipos de cuotas (1X2 y Doble Oportunidad).")

    unidos, solo_1x2, solo_dc = unir(p_1x2, p_dc)
    con_alerta = [u for u in unidos if u["alertas"]]

    print(f"\nUnidos: {len(unidos)} | solo 1X2: {len(solo_1x2)} | "
          f"solo DC: {len(solo_dc)} | con alertas: {len(con_alerta)}")

    if solo_1x2:
        print("\nSin pareja en Doble Oportunidad (liga cerrada o alias faltante):")
        for p in solo_1x2:
            print(f"  [{p['liga']}] {p['fecha']} {p['hora']} {p['local']} vs {p['visitante']}")
    if solo_dc:
        print("\nSin pareja en 1X2:")
        for p in solo_dc:
            print(f"  [{p['liga']}] {p['fecha']} {p['hora']} {p['local']} vs {p['visitante']}")
    if con_alerta:
        print("\nAlertas de validacion:")
        for u in con_alerta:
            print(f"  {u['local']} vs {u['visitante']}: {'; '.join(u['alertas'])}")

    with open(f"{args.salida}.json", "w", encoding="utf-8") as fh:
        json.dump({"unidos": unidos,
                   "solo_1x2": solo_1x2,
                   "solo_dc": solo_dc}, fh, ensure_ascii=False, indent=2)

    campos = ["liga", "fecha", "hora", "local", "visitante", "1", "X", "2",
              "1X", "X2", "12", "similitud", "alertas"]
    with open(f"{args.salida}.csv", "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=campos, extrasaction="ignore")
        w.writeheader()
        for u in unidos:
            w.writerow({**u, "alertas": " | ".join(u["alertas"])})

    print(f"\nGuardado: {args.salida}.json y {args.salida}.csv")


if __name__ == "__main__":
    main()
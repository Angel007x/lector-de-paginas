import sys
import asyncio
import subprocess
from datetime import datetime
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse

from normalizer import normalize_files
from matcher import match_events
from surebet_engine import find_surebets_for_match
from pathlib import Path

BET365_TRIGGER = Path("./data/bet365_trigger.txt")
BET365_DONE = Path("./data/bet365_done.txt")
BETANO_TRIGGER = Path("./data/betano_trigger.txt")
BETANO_DONE = Path("./data/betano_done.txt")
APUESTA_TOTAL_TRIGGER = Path("./data/apuesta_total_trigger.txt")
APUESTA_TOTAL_DONE = Path("./data/apuesta_total_done.txt")

if sys.platform == 'win32':
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

app = FastAPI()

# Estado global en memoria para entrega inmediata al refrescar (F5)
LAST_STATE = {
    "all_matches": [],
    "surebets": [],
    "scanner_status": "Iniciando escáner...",
    "last_update": None
}


class ConnectionManager:
    def __init__(self):
        self.active_connections: list[WebSocket] = []

    async def connect(self, websocket: WebSocket):
        await websocket.accept()
        self.active_connections.append(websocket)

        # Enviar inmediatamente los datos guardados al conectar o dar F5
        await websocket.send_json({
            "type": "init_state",
            "data": LAST_STATE
        })

    def disconnect(self, websocket: WebSocket):
        if websocket in self.active_connections:
            self.active_connections.remove(websocket)

    async def broadcast(self, data: dict):
        disconnected = []
        for connection in self.active_connections:
            try:
                await connection.send_json(data)
            except Exception:
                disconnected.append(connection)
        for conn in disconnected:
            self.disconnect(conn)


manager = ConnectionManager()


@app.get("/", response_class=HTMLResponse)
async def get_dashboard():
    with open("index.html", "r", encoding="utf-8") as f:
        return f.read()


@app.websocket("/ws/surebets")
async def websocket_endpoint(websocket: WebSocket):
    await manager.connect(websocket)
    try:
        while True:
            # Mantiene viva la conexión y detecta desconexiones reales
            await websocket.receive_text()
    except WebSocketDisconnect:
        manager.disconnect(websocket)
    except Exception:
        manager.disconnect(websocket)


def extraer_resumen_cuotas(match):
    resumen = {
        "match_name": f"{match['home']} vs {match['away']}",
        "sport": match.get("sport", "Fútbol"),
        "bookmakers": {}
    }

    for bookmaker, events in match["bookmakers"].items():
        datos_casa = {
            "1x2": {"1": "-", "X": "-", "2": "-"},
            "doble_oportunidad": {"1X": "-", "12": "-", "X2": "-"},
            "supercuota": None
        }

        for event in events:
            for market in event.get("markets", []):
                nombre_mercado = market.get("market_name", "").lower()
                market_id = str(market.get("market_id", ""))
                market_type = str(market.get("market_type", "")).lower()
                market_variant = str(market.get("market_variant", "")).lower()

                if "supercuota" in nombre_mercado or "super" in market_type or market_variant == "supercuota":
                    sc_odds = {}
                    for sel in market.get("selections", []):
                        outcomes = sel.get("outcomes", [])
                        cuota = sel.get("odds")
                        if "A" in outcomes:
                            sc_odds["1"] = cuota
                        elif "X" in outcomes:
                            sc_odds["X"] = cuota
                        elif "B" in outcomes:
                            sc_odds["2"] = cuota
                        else:
                            sc_odds[sel.get("name", "Sel")] = cuota
                    if sc_odds:
                        datos_casa["supercuota"] = sc_odds

                elif "doble" in nombre_mercado or market_id == "10114" or "double" in market_type:
                    for sel in market.get("selections", []):
                        outcomes = set(sel.get("outcomes", []))
                        cuota = sel.get("odds")
                        if outcomes == {"A", "X"}:
                            datos_casa["doble_oportunidad"]["1X"] = cuota
                        elif outcomes == {"A", "B"}:
                            datos_casa["doble_oportunidad"]["12"] = cuota
                        elif outcomes == {"X", "B"}:
                            datos_casa["doble_oportunidad"]["X2"] = cuota

                elif "resultado" in nombre_mercado or market_id == "40" or "1x2" in market_type:
                    for sel in market.get("selections", []):
                        outcomes = sel.get("outcomes", [])
                        cuota = sel.get("odds")
                        if "A" in outcomes:
                            datos_casa["1x2"]["1"] = cuota
                        elif "X" in outcomes:
                            datos_casa["1x2"]["X"] = cuota
                        elif "B" in outcomes:
                            datos_casa["1x2"]["2"] = cuota

        resumen["bookmakers"][bookmaker] = datos_casa

    return resumen


def procesar_archivos_locales():
    """Carga los JSON actuales si existen para que haya datos desde el segundo 0."""
    try:
        events = normalize_files()
        matches = match_events(events)
        lista_general = []
        lista_surebets = []

        for match in matches:
            lista_general.append(extraer_resumen_cuotas(match))
            opps = find_surebets_for_match(match)
            lista_surebets.extend(opps)

        LAST_STATE["all_matches"] = lista_general
        LAST_STATE["surebets"] = lista_surebets
        LAST_STATE["last_update"] = datetime.now().strftime("%H:%M:%S")
    except Exception as e:
        print(f"[INFO] Sin datos previos cacheados aún: {e}")


async def actualizar_estado_escaner(texto: str):
    LAST_STATE["scanner_status"] = texto
    await manager.broadcast({
        "type": "status",
        "data": {
            "scanner_status": texto,
            "last_update": LAST_STATE["last_update"]
        }
    })


async def background_scanner():
    # Cargar datos existentes en disco inmediatamente al arrancar el servidor
    procesar_archivos_locales()
    await actualizar_estado_escaner("A la espera de la siguiente ejecución...")

    await asyncio.sleep(3)

    proceso_bet365 = subprocess.Popen([sys.executable, "scraper_bet365.py"])
    proceso_betano = subprocess.Popen([sys.executable, "scraper_betano.py"])
    proceso_apuesta_total = subprocess.Popen([sys.executable, "scraper_apuesta_total.py"])

    while True:
        try:
            print("\n" + "=" * 50)
            print("[RADAR] Iniciando nuevo ciclo de escaneo automático...")
            print("=" * 50)

            await actualizar_estado_escaner("Escaneando Bet365, Betano y Apuesta Total...")

            print("[RADAR] Disparando ciclos en paralelo (Bet365, Betano, Apuesta Total)...")

            BET365_TRIGGER.parent.mkdir(parents=True, exist_ok=True)

            for trigger_path, done_path in [
                (BET365_TRIGGER, BET365_DONE),
                (BETANO_TRIGGER, BETANO_DONE),
                (APUESTA_TOTAL_TRIGGER, APUESTA_TOTAL_DONE),
            ]:
                if done_path.exists():
                    done_path.unlink(missing_ok=True)
                trigger_path.write_text("run\n", encoding="utf-8")

            async def esperar_residente(nombre: str, proc: subprocess.Popen, done_path: Path):
                print(f"[RADAR] [{nombre}] Esperando ciclo residente...")
                inicio = asyncio.get_running_loop().time()
                timeout_seg = 150
                while not done_path.exists():
                    if proc.poll() is not None:
                        print(f"[RADAR] [{nombre}] El proceso residente terminó con código {proc.returncode}")
                        return (nombre, proc.returncode)
                    if asyncio.get_running_loop().time() - inicio > timeout_seg:
                        print(f"[RADAR] [{nombre}] Tiempo de espera agotado en este ciclo.")
                        return (nombre, 1)
                    await asyncio.sleep(1)
                try:
                    done_path.unlink(missing_ok=True)
                except Exception:
                    pass
                print(f"[RADAR] [{nombre}] Terminó con código 0")
                return (nombre, 0)

            tareas = [
                esperar_residente("Bet365", proceso_bet365, BET365_DONE),
                esperar_residente("Betano", proceso_betano, BETANO_DONE),
                esperar_residente("Apuesta Total", proceso_apuesta_total, APUESTA_TOTAL_DONE),
            ]

            resultados = await asyncio.gather(*tareas, return_exceptions=True)
            print(f"[RADAR] Resultados paralelo: {resultados}")

            await actualizar_estado_escaner("Analizando cuotas y buscando surebets...")

            events = normalize_files()
            matches = match_events(events)
            print(f"[RADAR] Partidos coincidentes detectados: {len(matches)}")

            lista_general_partidos = []
            lista_surebets = []

            for match in matches:
                resumen_match = extraer_resumen_cuotas(match)
                lista_general_partidos.append(resumen_match)

                opportunities = find_surebets_for_match(match)
                lista_surebets.extend(opportunities)

            hora_actual = datetime.now().strftime("%H:%M:%S")
            LAST_STATE["all_matches"] = lista_general_partidos
            LAST_STATE["surebets"] = lista_surebets
            LAST_STATE["last_update"] = hora_actual
            LAST_STATE["scanner_status"] = f"A la espera de la siguiente ejecución (Último: {hora_actual})"

            await manager.broadcast({
                "type": "init_state",
                "data": LAST_STATE
            })

            print(f"[RADAR] Ciclo completado. Surebets: {len(lista_surebets)} | Partidos escaneados: {len(lista_general_partidos)}")

        except Exception as error:
            print(f"[ERROR EN WORKER]: {error}")
            await actualizar_estado_escaner("Error en ciclo. Reintentando en 3m...")

        print("[RADAR] En espera... Próximo escaneo en 1 minutos.")
        await asyncio.sleep(60)

@app.on_event("startup")
async def startup_event():
    asyncio.create_task(background_scanner())
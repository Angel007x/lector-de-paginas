import asyncio
import json
import re
import subprocess
import unicodedata
from datetime import datetime
from pathlib import Path
from time import perf_counter
from urllib.parse import urljoin
from zoneinfo import ZoneInfo
import os
from playwright.async_api import async_playwright
from browser_manager import BrowserManager

# ==========================================
# CONFIGURACION
# ==========================================

URL = "https://www.betano.pe/"
TIMEZONE = ZoneInfo("America/Lima")
OUTPUT_FILE = Path("./data/betano.json")
BETANO_TRIGGER = Path("./data/betano_trigger.txt")
BETANO_DONE = Path("./data/betano_done.txt")
OCULTAR_VENTANA_BETANO = True  # Ponlo en False si quieres ver la ventana un rato
FOOTBALL_TAB_SELECTOR = '[data-qa="TopEventsV2-sport-picker-FOOT"]'
DOUBLE_CHANCE_TAB_SELECTOR = '[data-qa="TopEventsV2-market-tab-4"]'
EVENT_CARD_SELECTOR = 'div[data-qa="event-card"]'
SHOW_MORE_BUTTON_SELECTOR = 'button[data-qa="TopEventsV2-show-more-button"]'
VALID_SELECTION_LABELS = {"1", "X", "2", "1X", "12", "2X", "X2"}
MAX_SHOW_MORE_CLICKS = 25
RUTAS_BRAVE = [
    r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
    os.path.expandvars(
        r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\Application\brave.exe"
    ),
]
BRAVE_PATH = next((ruta for ruta in RUTAS_BRAVE if os.path.exists(ruta)), None)

# ==========================================
# PARSEO DE FECHA / HORA Y CUOTAS
# ==========================================

def build_event_datetime(date_str: str, time_str: str, now: datetime) -> str | None:
    date_str = (date_str or "").strip()
    time_str = (time_str or "").strip()

    match = re.fullmatch(r"(\d{1,2})/(\d{1,2})", date_str)
    time_match = re.fullmatch(r"(\d{1,2}):(\d{2})", time_str)
    if not match or not time_match:
        return None

    day = int(match.group(1))
    month = int(match.group(2))
    hour = int(time_match.group(1))
    minute = int(time_match.group(2))

    year = now.year
    try:
        dt = datetime(year, month, day, hour, minute, tzinfo=TIMEZONE)
    except ValueError:
        return None

    if (dt - now).days > 180:
        dt = dt.replace(year=year - 1)
    elif (now - dt).days > 180:
        dt = dt.replace(year=year + 1)

    return dt.isoformat()


def parse_odds(raw_text: str) -> float | None:
    if not raw_text:
        return None
    cleaned = raw_text.strip().replace(",", ".")
    try:
        val = float(cleaned)
        return val if val > 1.0 else None
    except ValueError:
        return None


def clean_selections(raw_selections: list[dict] | None) -> list[dict]:
    cuotas_limpias = []
    for s in raw_selections or []:
        odds = parse_odds(s.get("cuota_raw", ""))
        nombre = re.sub(r"\s+", " ", (s.get("nombre") or "").strip()).upper()
        if odds is not None and nombre in VALID_SELECTION_LABELS:
            cuotas_limpias.append({
                "selection_id": s.get("selection_id"),
                "nombre": nombre,
                "cuota": odds,
            })
    return cuotas_limpias


def _normalize_text(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", (text or "").strip().lower())
    return " ".join("".join(ch for ch in nfkd if not unicodedata.combining(ch)).split())




# ==========================================
# PASO PREVIO: SELECCIONAR FUTBOL
# ==========================================

async def _get_selected_sport_qa(page) -> str | None:
    return await page.evaluate(
        """() => {
            const selected = document.querySelector('[data-qa^="TopEventsV2-sport-picker-"][data-qa-selected]');
            return selected ? selected.getAttribute("data-qa") : null;
        }"""
    )



async def _log_bad_responses(response):
    if response.status >= 400:
        url = response.url
        if any(k in url.lower() for k in ("betano", "event", "sport", "foot", "market", "api")):
            print(f"   [NET][{response.status}] {url}")

async def dismiss_landing_modal(page) -> None:
    modal = page.locator('[data-testid="landing-modal"]').first
    try:
        if await modal.count() == 0:
            return

        if not await modal.is_visible():
            return

        print("   [MODAL] Detectado 'Welcome landing modal'; intentando cerrar...")

        # 1. Buscar botón de cierre dentro del modal
        close_candidates = modal.locator(
            'button[aria-label*="close" i], '
            'button[aria-label*="cerrar" i], '
            'button[data-testid*="close" i], '
            'button:has-text("×"), '
            'button:has-text("Aceptar"), '
            'button:has-text("Continuar"), '
            'button:has-text("Entendido")'
        )
        if await close_candidates.count() > 0:
            try:
                await close_candidates.first.click(timeout=3000)
                await page.wait_for_timeout(300)
            except Exception:
                pass

        # 2. Probar tecla Escape si sigue visible
        if await modal.count() > 0 and await modal.is_visible():
            try:
                await page.keyboard.press("Escape")
                await page.wait_for_timeout(300)
            except Exception:
                pass

        # 3. Respaldo final: quitar el modal bloqueante del DOM si persiste
        if await modal.count() > 0:
            await modal.evaluate(
                """(el) => {
                    el.remove();
                    document.querySelectorAll('.vfm--overlay, .vfm').forEach((ov) => ov.remove());
                }"""
            )
            await page.wait_for_timeout(200)
            print("   [MODAL] Modal cerrado/removido; puntero libre.")

    except Exception as err:
        print(f"   [MODAL] Aviso al cerrar modal: {err}")


async def dismiss_popups_and_cookies(page) -> None:
    await dismiss_landing_modal(page)
    cookie_selectors = [
        '#onetrust-accept-btn-handler',
        '#onetrust-reject-all-handler',
        'button:has-text("Aceptar todas")',
        'button:has-text("Aceptar")',
        'button:has-text("Rechazar todas")',
        '[id*="cookie" i] button',
        '[class*="cookie" i] button',
    ]
    for sel in cookie_selectors:
        loc = page.locator(sel).first
        try:
            if await loc.count() > 0 and await loc.is_visible():
                await loc.click(timeout=2500)
                await page.wait_for_timeout(300)
                print(f"   [COOKIES] Popup cerrado usando selector: {sel}")
                break
        except Exception:
            continue


async def select_football_first(page) -> None:
    print("[paso 3] Seleccionando categoría Fútbol...")
    football_tab = page.locator(FOOTBALL_TAB_SELECTOR).first
    listener_attached = False
    blocked_403 = False

    async def _on_response(response):
        nonlocal blocked_403
        await _log_bad_responses(response)
        if response.status == 403 and any(
            k in response.url.lower() for k in ("top-events-v2", "sportid=foot", "upcoming-coupons")
        ):
            blocked_403 = True

    try:
        if await football_tab.count() == 0:
            print("   [FOOT][FAIL] No se encontró el selector de Fútbol.")
            return

        before_qa = await _get_selected_sport_qa(page)
        print(f"   [FOOT] Deporte seleccionado antes del clic: {before_qa}")

        if before_qa == "TopEventsV2-sport-picker-FOOT":
            print("   [FOOT][OK] Fútbol ya está marcado con data-qa-selected.")
            return

        await football_tab.scroll_into_view_if_needed(timeout=10000)
        await page.wait_for_timeout(500)

        page.on("response", _on_response)
        listener_attached = True

        # Solo hacer clic si aún no está seleccionado
        current_qa = await _get_selected_sport_qa(page)
        if current_qa != "TopEventsV2-sport-picker-FOOT":
            try:
                await football_tab.click(timeout=4000)
            except Exception:
                await football_tab.evaluate("(el) => el.click()")

        deadline = perf_counter() + 6.0
        after_qa = current_qa
        while perf_counter() < deadline:
            await page.wait_for_timeout(250)
            after_qa = await _get_selected_sport_qa(page)
            if after_qa == "TopEventsV2-sport-picker-FOOT":
                break

        if after_qa == "TopEventsV2-sport-picker-FOOT":
            if blocked_403:
                print("   [FOOT][BLOQUEADO 403] Betano rechazó la carga de Fútbol (403 Forbidden).")
                return

            cards_deadline = perf_counter() + 10.0
            cards = await page.locator(EVENT_CARD_SELECTOR).count()
            while perf_counter() < cards_deadline and cards == 0 and not blocked_403:
                await page.wait_for_timeout(300)
                cards = await page.locator(EVENT_CARD_SELECTOR).count()

            if cards > 0:
                await page.wait_for_timeout(700)
                cards = await page.locator(EVENT_CARD_SELECTOR).count()
                sample_teams = await page.locator(EVENT_CARD_SELECTOR).first.inner_text()
                first_line = sample_teams.splitlines()[0] if sample_teams else ""
                print(f"   [FOOT][OK] Confirmado: activo '{after_qa}' | tarjetas={cards} | muestra='{first_line}'")
            elif blocked_403:
                print("   [FOOT][BLOQUEADO 403] Llegó 403 mientras cargaban las tarjetas de Fútbol.")
            else:
                print(f"   [FOOT][AVISO] Activo '{after_qa}', pero siguen apareciendo 0 tarjetas.")
        else:
            cards = await page.locator(EVENT_CARD_SELECTOR).count()
            print(f"   [FOOT][NO CONFIRMADO] Sigue activo '{after_qa}' | tarjetas={cards}")

    except Exception as err:
        print(f"   [FOOT][ERROR] Al seleccionar Fútbol: {err}")

    finally:
        if listener_attached:
            page.remove_listener("response", _on_response)



# EXTRACCION DEL DOM
# ==========================================

async def fetch_raw_cards(page) -> list[dict]:
    return await page.locator(EVENT_CARD_SELECTOR).evaluate_all(
        """(cards) => cards.map((card, idx) => {
            const eventId = card.getAttribute("data-evtid") || "";

            const dtContainer = card.querySelector('[data-qa="upcoming-event-card-date-time"]');
            const dtSpans = dtContainer ? Array.from(dtContainer.querySelectorAll("span")) : [];
            const dateText = dtSpans[0] ? dtSpans[0].textContent.trim() : "";
            const timeText = dtSpans[1] ? dtSpans[1].textContent.trim() : "";

            const linkEl = card.querySelector('a[data-qa="pre-event"]');
            const href = linkEl ? (linkEl.getAttribute("href") || "") : "";
            const titleAttr = linkEl ? (linkEl.getAttribute("title") || "") : "";

            const participantsBox = card.querySelector('[data-qa="participants"]');
            const teamNames = [];
            if (participantsBox) {
                for (const row of participantsBox.children) {
                    const textEls = Array.from(row.querySelectorAll("div")).filter((el) => {
                        const txt = (el.textContent || "").trim();
                        return txt.length > 0 && !el.querySelector("div") && !el.querySelector("img") && !el.querySelector("svg");
                    });
                    if (textEls.length > 0) {
                        teamNames.push(textEls[textEls.length - 1].textContent.trim());
                    }
                }
            }

            const leagueEl = card.querySelector('[data-qa="league-sport-badge"] span');
            const leagueText = leagueEl ? leagueEl.textContent.trim() : "";

            const selectionEls = Array.from(card.querySelectorAll('[data-qa="event-selection"]'));
            const selections = selectionEls.map((sel) => {
                const selnId = sel.getAttribute("data-selnid") || "";
                const nameEl = sel.querySelector('.s-name');
                const selName = (nameEl?.textContent || "").trim();

                const spans = Array.from(sel.querySelectorAll("span"));
                let oddsText = "";
                for (let i = spans.length - 1; i >= 0; i--) {
                    const t = (spans[i].textContent || "").trim();
                    if (/^\d+(?:[.,]\d+)?$/.test(t)) {
                        oddsText = t;
                        break;
                    }
                }

                return {
                    selection_id: selnId,
                    nombre: selName,
                    cuota_raw: oddsText
                };
            });

            return {
                card_index: idx,
                event_id: eventId,
                date_raw: dateText,
                time_raw: timeText,
                teams: teamNames,
                league: leagueText,
                title_attr: titleAttr,
                href: href,
                selections: selections
            };
        })"""
    )


async def parse_visible_cards(page, now: datetime, seen_ids: set[str]) -> tuple[list[dict], int]:
    total_dom_cards = await page.locator(EVENT_CARD_SELECTOR).count()
    raw_cards = await fetch_raw_cards(page)
    new_events = []

    for item in raw_cards:
        event_id = str(item.get("event_id") or "").strip()
        key = event_id or f"idx_{item.get('card_index', -1)}"

        if key in seen_ids:
            continue
        seen_ids.add(key)

        teams = [t for t in (item.get("teams") or []) if t]
        team_a = teams[0] if len(teams) > 0 else ""
        team_b = teams[1] if len(teams) > 1 else ""

        cuotas_limpias = clean_selections(item.get("selections"))
        href = item.get("href") or ""
        full_url = urljoin(URL, href) if href else None

        evento = {
            "event_id": event_id or None,
            "partido": f"{team_a} vs {team_b}".strip(" vs"),
            "equipos": {"local": team_a, "visitante": team_b},
            "liga": item.get("league") or item.get("title_attr") or None,
            "fecha_hora_texto": f"{item.get('date_raw', '')} {item.get('time_raw', '')}".strip(),
            "fecha_inicio": build_event_datetime(
                item.get("date_raw", ""),
                item.get("time_raw", ""),
                now
            ),
            "url": full_url,
            "resultado_partido": cuotas_limpias,
            "doble_oportunidad": []
        }
        new_events.append(evento)

    print(f"   [análisis] Tarjetas en DOM={total_dom_cards} | Partidos nuevos añadidos={len(new_events)}")
    return new_events, total_dom_cards


async def click_show_more_if_available(page, prev_dom_count: int) -> bool:
    btn = page.locator(SHOW_MORE_BUTTON_SELECTOR).first
    try:
        if await btn.count() == 0:
            print("   [más eventos] Botón no presente; no hay más partidos que desplegar.")
            return False

        if not await btn.is_visible() or await btn.is_disabled():
            print("   [más eventos] Botón no visible o deshabilitado.")
            return False

        await btn.scroll_into_view_if_needed(timeout=10000)
        await page.wait_for_timeout(250)
        await btn.click(timeout=10000, force=True)

        deadline = perf_counter() + 7.0
        new_count = prev_dom_count
        while perf_counter() < deadline:
            await page.wait_for_timeout(250)
            new_count = await page.locator(EVENT_CARD_SELECTOR).count()
            if new_count > prev_dom_count:
                break

        await page.wait_for_timeout(450)
        print(f"   [más eventos] Clic realizado -> tarjetas {prev_dom_count} a {new_count}")
        return new_count > prev_dom_count

    except Exception as err:
        print(f"   [más eventos] Error al hacer clic: {err}")
        return False






async def analyze_football_events(page) -> list[dict]:


    
    print("[paso 4] Analizando partidos de fútbol y desplegando 'MÁS EVENTOS'...")
    now = datetime.now(TIMEZONE)
    seen_ids: set[str] = set()
    all_events: list[dict] = []
    clicks_done = 0

    while True:
        print(f"\n--- Bloque {clicks_done + 1} ---")
        batch, dom_count = await parse_visible_cards(page, now, seen_ids)
        all_events.extend(batch)
        print(f"   [acumulado] Total partidos analizados: {len(all_events)}")

        if clicks_done >= MAX_SHOW_MORE_CLICKS:
            print(f"   [límite] Se alcanzó MAX_SHOW_MORE_CLICKS={MAX_SHOW_MORE_CLICKS}.")
            break

        if not await click_show_more_if_available(page, dom_count):
            break

        clicks_done += 1

    return all_events


# ==========================================
# SEGUNDO MERCADO: DOBLE OPORTUNIDAD
# ==========================================

def _selections_signature(raw_cards: list[dict]) -> tuple:
    sig = []
    for item in raw_cards[:5]:
        sels = tuple(
            (s.get("selection_id"), s.get("nombre"), s.get("cuota_raw"))
            for s in (item.get("selections") or [])
        )
        sig.append((item.get("event_id"), sels))
    return tuple(sig)


async def find_double_chance_tab(page):
    picker = page.locator('[data-qa="TopEventsV2-sports-picker-container"]').first
    if await picker.count() > 0:
        await picker.scroll_into_view_if_needed(timeout=5000)
    else:
        await page.evaluate("window.scrollTo(0, 0)")
    await page.wait_for_timeout(400)

    contexts = [page] + [f for f in page.frames if f != page.main_frame]

    for ctx in contexts:
        # 1) Buscar pestañas por atributo data-qa
        tabs = ctx.locator('[data-qa^="TopEventsV2-market-tab-"]')
        tab_count = await tabs.count()
        if tab_count > 0:
            found_texts = []
            target = None
            for i in range(tab_count):
                item = tabs.nth(i)
                try:
                    raw_txt = (await item.inner_text()).strip()
                    qa_attr = await item.get_attribute("data-qa")
                    found_texts.append(f"{qa_attr}='{raw_txt}'")
                    if "doble oportunidad" in _normalize_text(raw_txt):
                        target = item
                except Exception:
                    continue

            print(f"   [doble oportunidad] Pestañas data-qa detectadas: {found_texts}")
            if target is not None:
                return target

        # 2) Respaldo: buscar botones / tabs / elementos interactivos con el texto
        candidates = ctx.locator(
            'button, [role="tab"], [data-qa*="market"], [class*="market"]'
        )
        cand_count = await candidates.count()
        for i in range(cand_count):
            el = candidates.nth(i)
            try:
                txt = _normalize_text(await el.inner_text())
                if txt == "doble oportunidad" or "doble oportunidad" in txt:
                    if len(txt) <= 40:
                        print(f"   [doble oportunidad] Encontrada en elemento interactivo: '{txt}'")
                        return el
            except Exception:
                continue

        # 3) Último respaldo por texto directo
        by_text = ctx.get_by_text("Doble oportunidad", exact=False).first
        if await by_text.count() > 0:
            print("   [doble oportunidad] Encontrada por texto directo 'Doble oportunidad'.")
            return by_text

    return None


async def select_double_chance_tab(page) -> bool:
    print("\n[paso 4b] Seleccionando mercado 'Doble oportunidad'...")
    try:
        before_cards = await fetch_raw_cards(page)
        before_sig = _selections_signature(before_cards)

        tab = await find_double_chance_tab(page)
        if tab is None:
            print("   [doble oportunidad] No se encontró la pestaña tras hacer scroll arriba.")
            return False

        await tab.scroll_into_view_if_needed(timeout=10000)
        await page.wait_for_timeout(250)

        # Intentar clic normal primero; si no cambia el DOM, forzar clic o disparar click vía JS
        await tab.click(timeout=10000)

        deadline = perf_counter() + 4.0
        changed = False
        while perf_counter() < deadline:
            await page.wait_for_timeout(250)
            after_cards = await fetch_raw_cards(page)
            if _selections_signature(after_cards) != before_sig:
                changed = True
                break

        if not changed:
            await tab.click(timeout=10000, force=True)
            deadline = perf_counter() + 4.0
            while perf_counter() < deadline:
                await page.wait_for_timeout(250)
                after_cards = await fetch_raw_cards(page)
                if _selections_signature(after_cards) != before_sig:
                    changed = True
                    break

        if not changed:
            await tab.evaluate("(el) => el.click()")
            await page.wait_for_timeout(1000)
            after_cards = await fetch_raw_cards(page)
            changed = _selections_signature(after_cards) != before_sig

        print(
            f"   [doble oportunidad] "
            f"Clic ejecutado (cuotas cambiaron en DOM={changed})."
        )

        return changed
    except Exception as err:
        print(f"   [doble oportunidad] Error al hacer clic en 'Doble oportunidad': {err}")
        return False


async def attach_double_chance_odds(page, events: list[dict]) -> None:
    if not events:
        return

    switched = await select_double_chance_tab(page)
    if not switched:
        return

    raw_cards = await fetch_raw_cards(page)
    odds_by_id: dict[str, list[dict]] = {}
    odds_by_index: dict[int, list[dict]] = {}

    for item in raw_cards:
        idx = item.get("card_index", -1)
        event_id = str(item.get("event_id") or "").strip()
        cleaned = clean_selections(item.get("selections"))
        if event_id:
            odds_by_id[event_id] = cleaned
        if idx >= 0:
            odds_by_index[idx] = cleaned

    updated_count = 0
    for idx, ev in enumerate(events):
        ev_id = str(ev.get("event_id") or "").strip()
        if ev_id and ev_id in odds_by_id:
            ev["doble_oportunidad"] = odds_by_id[ev_id]
        elif idx in odds_by_index:
            ev["doble_oportunidad"] = odds_by_index[idx]

        if ev["doble_oportunidad"]:
            updated_count += 1

    print(f"   [doble oportunidad] Partidos con cuotas agregadas: {updated_count}/{len(events)}")


# ==========================================
# MAIN
# ==========================================

async def main():
    start = perf_counter()
    pw = None
    browser = None
    brave_proc = None

    try:
        print("[paso 1] Conectando a Brave vía CDP...")
        pw = await async_playwright().start()

        profile_dir = str((Path(__file__).resolve().parent / "pw_brave_cdp"))
        cdp_url = "http://127.0.0.1:9222"

        # Si Brave no está escuchando en 9222, lo lanzamos sin flags de automatización de Playwright
        if BRAVE_PATH:
            print(f"   [BRAVE] Lanzando con perfil aislado: {profile_dir}")
            brave_proc = subprocess.Popen(
                [
                    BRAVE_PATH,
                    f"--user-data-dir={profile_dir}",
                    "--remote-debugging-port=9222",
                    "--no-first-run",
                    "--no-default-browser-check",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            await asyncio.sleep(2.0)

        browser = await pw.chromium.connect_over_cdp(cdp_url)
        context = browser.contexts[0] if browser.contexts else await browser.new_context()
        page = context.pages[0] if context.pages else await context.new_page()

        print(f"[paso 2] Abriendo {URL}...")
        await page.goto(URL, wait_until="domcontentloaded")
        await page.wait_for_selector(EVENT_CARD_SELECTOR, timeout=30000)
        await page.wait_for_timeout(1200)
        await dismiss_popups_and_cookies(page)
        await page.wait_for_timeout(1500)

        # 1. Filtrar primero por Fútbol antes de analizar o expandir
        await select_football_first(page)

        # 2. Analizar partidos visibles y desplegar 'MÁS EVENTOS' hasta tener todo expandido
        results = await analyze_football_events(page)

        # 3. Cambiar a 'Doble oportunidad' y recorrer todos los partidos para añadir esas cuotas
        await attach_double_chance_odds(page, results)

        print(f"\n[paso 5] Guardando en {OUTPUT_FILE}...")
        OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
            json.dump(results, f, ensure_ascii=False, indent=2)

        con_doble = sum(1 for r in results if r.get("doble_oportunidad"))
        print("\n========== RESUMEN ==========")
        print("Partidos extraídos:", len(results))
        print("Con Doble oportunidad:", con_doble)
        print("Tiempo total:", round(perf_counter() - start, 2), "s")
        print("Archivo:", str(OUTPUT_FILE))

    except Exception as error:
        print(f"[ERROR GENERAL] {type(error).__name__}: {error}")

    finally:
        if browser:
            try:
                await browser.close()
            except Exception:
                pass
        if brave_proc and brave_proc.poll() is None:
            try:
                brave_proc.terminate()
            except Exception:
                pass
        if pw:
            try:
                await pw.stop()
            except Exception:
                pass
        print("[paso 6] Navegador cerrado.")

if __name__ == "__main__":
    asyncio.run(main())
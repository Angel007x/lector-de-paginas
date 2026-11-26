import asyncio
import json
import re
from datetime import datetime
from pathlib import Path
from time import perf_counter
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

from browser_manager import BrowserManager

# ==========================================
# CONFIGURACION
# ==========================================

URL = "https://www.betano.pe/"
TIMEZONE = ZoneInfo("America/Lima")
OUTPUT_FILE = Path("./data/betano.json")

FOOTBALL_TAB_SELECTOR = '[data-qa="TopEventsV2-sport-picker-FOOT"]'
EVENT_CARD_SELECTOR = 'div[data-qa="event-card"]'
SHOW_MORE_BUTTON_SELECTOR = 'button[data-qa="TopEventsV2-show-more-button"]'

MAX_SHOW_MORE_CLICKS = 25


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


# ==========================================
# DIAGNOSTICO DE ESTADO EN PANTALLA
# ==========================================

async def print_diag(page, tag: str, failed_responses: list[str]) -> None:
    try:
        cards = await page.locator(EVENT_CARD_SELECTOR).count()
        more_btns = await page.locator(SHOW_MORE_BUTTON_SELECTOR).count()
        foot_sel = await page.locator(FOOTBALL_TAB_SELECTOR).first.get_attribute("data-qa-selected")
        body_txt = await page.locator("body").inner_text(timeout=2000)
        has_err_msg = "problema al cargar los datos" in body_txt.lower()
        print(
            f"   [DIAG:{tag}] url={page.url} | foot_selected={foot_sel!r} | "
            f"cards={cards} | more_btns={more_btns} | msg_error={has_err_msg}"
        )
        if failed_responses:
            print(f"   [DIAG:{tag}] Respuestas HTTP >= 400 recientes: {failed_responses[-5:]}")
    except Exception as e:
        print(f"   [DIAG:{tag}] Error leyendo diagnóstico: {e}")


# ==========================================
# EXTRACCION DESDE EL DOM
# ==========================================

async def select_football_if_present(page, failed_responses: list[str]) -> None:
    football_tab = page.locator(FOOTBALL_TAB_SELECTOR).first
    try:
        if await football_tab.count() == 0 or not await football_tab.is_visible():
            print("   [FOOT] Pestaña no encontrada o no visible.")
            return

        is_selected = await football_tab.get_attribute("data-qa-selected")
        if is_selected is None:
            await football_tab.click(timeout=10000, force=True)
            await page.wait_for_timeout(1500)
            await print_diag(page, "tras_clic_FOOT_force", failed_responses)
        else:
            print("   [FOOT] Ya estaba seleccionado.")
    except Exception as err:
        print(f"   [FOOT] Error al seleccionar fútbol: {err}")


async def parse_visible_cards(page, now: datetime, seen_ids: set[str]) -> tuple[list[dict], int]:
    total_dom_cards = await page.locator(EVENT_CARD_SELECTOR).count()

    raw_cards = await page.locator(EVENT_CARD_SELECTOR).evaluate_all(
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
                const nameEl = sel.querySelector(".s-name");
                const selName = nameEl ? nameEl.textContent.trim() : "";

                const spans = Array.from(sel.querySelectorAll("span"));
                let oddsText = "";
                for (let i = spans.length - 1; i >= 0; i--) {
                    const t = (spans[i].textContent || "").trim();
                    if (/^\\d+(?:[.,]\\d+)?$/.test(t)) {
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

    new_events = []

    for item in raw_cards:
        idx = item.get("card_index", -1)
        event_id = str(item.get("event_id") or "").strip()

        if event_id and event_id in seen_ids:
            continue
        if event_id:
            seen_ids.add(event_id)

        teams = [t for t in (item.get("teams") or []) if t]
        team_a = teams[0] if len(teams) > 0 else ""
        team_b = teams[1] if len(teams) > 1 else ""

        cuotas_limpias = []
        for s in item.get("selections") or []:
            odds = parse_odds(s.get("cuota_raw", ""))
            if odds is not None:
                cuotas_limpias.append({
                    "selection_id": s.get("selection_id"),
                    "nombre": s.get("nombre"),
                    "cuota": odds
                })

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
            "cuotas": cuotas_limpias
        }
        new_events.append(evento)

    print(f"   [parse] DOM={total_dom_cards} | Nuevos={len(new_events)}")
    return new_events, total_dom_cards


async def click_show_more_if_available(page, prev_dom_count: int, failed_responses: list[str]) -> bool:
    btn = page.locator(SHOW_MORE_BUTTON_SELECTOR).first
    try:
        if await btn.count() == 0:
            print("   [show_more] No hay botón 'MÁS EVENTOS'.")
            return False

        if not await btn.is_visible() or await btn.is_disabled():
            print("   [show_more] Botón 'MÁS EVENTOS' no disponible.")
            return False

        await btn.scroll_into_view_if_needed(timeout=10000)
        await page.wait_for_timeout(250)
        await btn.click(timeout=10000, force=True)

        deadline = perf_counter() + 6.0
        new_count = prev_dom_count
        while perf_counter() < deadline:
            await page.wait_for_timeout(250)
            new_count = await page.locator(EVENT_CARD_SELECTOR).count()
            if new_count > prev_dom_count:
                break

        await page.wait_for_timeout(400)
        print(f"   [show_more] Tarjetas {prev_dom_count} -> {new_count}")
        if new_count <= prev_dom_count:
            await print_diag(page, "sin_crecimiento_show_more", failed_responses)
        return new_count > prev_dom_count

    except Exception as err:
        print(f"   [show_more] Error al hacer clic: {err}")
        return False


async def extract_all_events_with_pagination(page, failed_responses: list[str]) -> list[dict]:
    now = datetime.now(TIMEZONE)
    seen_ids: set[str] = set()
    all_events: list[dict] = []
    clicks_done = 0

    while True:
        print(f"\n--- Ronda {clicks_done + 1} ---")
        batch, dom_count = await parse_visible_cards(page, now, seen_ids)
        all_events.extend(batch)
        print(f"   [acumulado] Total eventos: {len(all_events)}")

        if clicks_done >= MAX_SHOW_MORE_CLICKS:
            print(f"   [paginación] Límite alcanzado ({MAX_SHOW_MORE_CLICKS}).")
            break

        if not await click_show_more_if_available(page, dom_count, failed_responses):
            break

        clicks_done += 1

    return all_events


# ==========================================
# MAIN
# ==========================================

async def main():
    browser = BrowserManager()
    start = perf_counter()
    failed_responses: list[str] = []

    try:
        await browser.start()
        page = await browser.context.new_page()
        browser.pages["betano"] = page

        page.on(
            "response",
            lambda res: failed_responses.append(f"{res.status} {res.url[:90]}")
            if res.status >= 400
            else None,
        )

        await page.goto(URL, wait_until="domcontentloaded")
        await page.wait_for_selector(EVENT_CARD_SELECTOR, timeout=30000)
        await print_diag(page, "carga_inicial", failed_responses)

        await select_football_if_present(page, failed_responses)

        results = await extract_all_events_with_pagination(page, failed_responses)

        OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
            json.dump(results, f, ensure_ascii=False, indent=2)

        print("\n========== RESUMEN ==========")
        print("Eventos extraídos:", len(results))
        print("Tiempo total:", round(perf_counter() - start, 2), "s")
        print("Archivo:", str(OUTPUT_FILE))

    except Exception as error:
        print(f"[ERROR GENERAL] {type(error).__name__}: {error}")

    finally:
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
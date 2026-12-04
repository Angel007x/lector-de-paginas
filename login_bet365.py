import os
import shutil
from pathlib import Path
from playwright.sync_api import sync_playwright

PERFIL_BET365 = Path("./perfil_bet365")
URL_BET365 = "https://www.bet365.pe/"

RUTAS_BRAVE = [
    r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
    os.path.expandvars(
        r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\Application\brave.exe"
    ),
]

BRAVE = next((r for r in RUTAS_BRAVE if os.path.exists(r)), None)


def main():
    # Si quieres empezar limpio cada vez que corres el login, descomenta las 2 líneas siguientes:
    # if PERFIL_BET365.exists():
    #     shutil.rmtree(PERFIL_BET365, ignore_errors=True)

    PERFIL_BET365.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        args_contexto = {
            "user_data_dir": str(PERFIL_BET365.resolve()),
            "headless": False,
            "viewport": {"width": 1366, "height": 768},
            "args": [
                "--disable-blink-features=AutomationControlled",
                "--restore-last-session=false",
                "--no-first-run",
            ],
        }

        if BRAVE:
            args_contexto["executable_path"] = BRAVE

        contexto = p.chromium.launch_persistent_context(**args_contexto)

        # Cerrar pestañas extra si Brave restauró varias y dejar solo una
        pagina = contexto.pages[0] if contexto.pages else contexto.new_page()
        for extra in contexto.pages[1:]:
            try:
                extra.close()
            except Exception:
                pass

        pagina.goto(URL_BET365, wait_until="domcontentloaded", timeout=60000)

        print("\n[LOGIN MANUAL]")
        print("1. Inicia sesión en Bet365 en la ventana abierta.")
        print("2. Espera a ver tu saldo o usuario ya cargado en pantalla.")
        print("3. Vuelve aquí y presiona ENTER para guardar y cerrar limpio...")
        input()

        # Cierra la página antes del contexto para que guarde el estado limpiamente
        try:
            pagina.close()
        except Exception:
            pass

        contexto.close()
        print("[OK] Perfil guardado en:", PERFIL_BET365.resolve())


if __name__ == "__main__":
    main()
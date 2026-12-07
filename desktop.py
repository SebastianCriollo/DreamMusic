"""DreamMusic como app de escritorio: el servidor Flask corre por dentro y se muestra
en una ventana propia (WebView2 de Windows), sin consola ni navegador.

Desarrollo:   .venv\\Scripts\\python desktop.py
Empaquetado:  .venv\\Scripts\\python build.py   (genera dist\\DreamMusic-Windows.zip)
"""
import os, socket, sys, threading, time

os.environ.setdefault("DREAMMUSIC_DESKTOP", "1")

import updater

# Sin consola (app empaquetada) no hay stdout/stderr: los mensajes van a un registro,
# útil si algo falla en el PC de alguien (%LOCALAPPDATA%\DreamMusic\dreammusic.log).
if sys.stdout is None or sys.stderr is None:
    os.makedirs(updater.DATA, exist_ok=True)
    _log = open(os.path.join(updater.DATA, "dreammusic.log"), "w", encoding="utf-8", buffering=1)
    sys.stdout = sys.stderr = _log
updater.use_updated()          # antes de importar yt_dlp: usa la versión más nueva descargada

import webview
import app as core


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_until_up(port, timeout=15):
    end = time.time() + timeout
    while time.time() < end:
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return True
        time.sleep(0.05)
    return False


def main():
    port = free_port()                    # puerto libre: no choca con otra app ni con iniciar.bat
    threading.Thread(target=lambda: core.app.run(host="127.0.0.1", port=port, threaded=True,
                                                 use_reloader=False),
                     daemon=True).start()
    wait_until_up(port)
    threading.Thread(target=updater.check_in_background, daemon=True).start()

    webview.settings["ALLOW_DOWNLOADS"] = True            # el ZIP del lote se puede guardar
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
    webview.create_window("DreamMusic", f"http://127.0.0.1:{port}/", width=1280, height=840,
                          min_size=(900, 620), background_color="#0b2c3b")
    # storage_path: conserva ajustes (localStorage) entre aperturas
    webview.start(private_mode=False, storage_path=os.path.join(updater.DATA, "webview"))


if __name__ == "__main__":
    main()
    os._exit(0)                           # cierra también descargas en curso al cerrar la ventana

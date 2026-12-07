"""Empaqueta DreamMusic como app de escritorio para Windows.

Uso (desde la carpeta del proyecto):
    .venv\\Scripts\\python build.py

Resultado:
    dist\\DreamMusic\\DreamMusic.exe     la app lista para usar
    dist\\DreamMusic-Windows.zip         lo que se comparte con los amigos

Necesita vendor\\bin\\ffmpeg.exe (versión "essentials" de gyan.dev) y Node.js instalado
(se copia su node.exe: yt-dlp lo usa para resolver los desafíos de YouTube).
"""
import json, os, shutil, subprocess, sys, zipfile

ROOT = os.path.dirname(os.path.abspath(__file__))
BUILD = os.path.join(ROOT, "build")
DIST = os.path.join(ROOT, "dist")
VENDOR = os.path.join(ROOT, "vendor", "bin")
APP = "DreamMusic"

README = """DreamMusic - Descargador de música
===================================

Cómo usarla
  1. Descomprime este ZIP donde quieras (por ejemplo en Documentos).
  2. Abre la carpeta DreamMusic y haz doble clic en DreamMusic.exe.
     Puedes crear un acceso directo: clic derecho > Enviar a > Escritorio.

La primera vez Windows puede mostrar "Windows protegió su PC", porque la app
no está firmada por una empresa. Pulsa "Más información" y "Ejecutar de todas formas".

Tu música se guarda en:  Música\\DreamMusic
yt-dlp (el motor de descarga) se actualiza solo; cuando haya una versión nueva,
la app te avisará abajo a la izquierda para que la reinicies.

No necesitas instalar nada más: ffmpeg y todo lo demás ya vienen incluidos.
"""


def step(msg):
    print(f"\n==> {msg}", flush=True)


def main():
    ffmpeg = os.path.join(VENDOR, "ffmpeg.exe")
    if not os.path.isfile(ffmpeg):
        sys.exit("Falta vendor\\bin\\ffmpeg.exe")
    node = os.path.join(VENDOR, "node.exe")
    if not os.path.isfile(node):
        found = shutil.which("node")
        if not found:
            sys.exit("Falta Node.js (instálalo o copia node.exe en vendor\\bin)")
        shutil.copy2(found, node)

    import yt_dlp.version
    os.makedirs(BUILD, exist_ok=True)
    info = os.path.join(BUILD, "build_info.json")
    with open(info, "w", encoding="utf-8") as f:
        json.dump({"yt_dlp": yt_dlp.version.__version__}, f)

    step(f"PyInstaller (yt-dlp {yt_dlp.version.__version__})")
    sep = os.pathsep
    subprocess.run([
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed",
        "--name", APP,
        "--icon", os.path.join(ROOT, "assets", "dreammusic.ico"),
        "--add-data", f"{os.path.join(ROOT, 'templates')}{sep}templates",
        "--add-data", f"{os.path.join(ROOT, 'static')}{sep}static",
        "--add-data", f"{info}{sep}.",
        "--add-binary", f"{ffmpeg}{sep}bin",
        "--add-binary", f"{node}{sep}bin",
        "--collect-all", "yt_dlp_ejs",          # scripts JS que usa yt-dlp con YouTube
        "--hidden-import", "updater",
        "--distpath", DIST, "--workpath", os.path.join(BUILD, "work"), "--specpath", BUILD,
        os.path.join(ROOT, "desktop.py"),
    ], check=True, cwd=ROOT)

    folder = os.path.join(DIST, APP)
    with open(os.path.join(folder, "LEEME.txt"), "w", encoding="utf-8") as f:
        f.write(README)

    step("Comprimiendo para compartir")
    out = os.path.join(DIST, f"{APP}-Windows.zip")
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for root, _, files in os.walk(folder):
            for name in files:
                full = os.path.join(root, name)
                z.write(full, os.path.join(APP, os.path.relpath(full, folder)))
    size = lambda p: sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(p) for f in fs)
    print(f"\nListo:\n  {folder}  ({size(folder) / 2**20:.0f} MB)\n  {out}  ({os.path.getsize(out) / 2**20:.0f} MB)")


if __name__ == "__main__":
    main()

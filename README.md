<p align="center">
  <img src="assets/banner.png" alt="DreamMusic — Descargador de música" width="720">
</p>

**DreamMusic** es un descargador de música con interfaz de escritorio. Busca canciones en YouTube
por nombre o enlace, las convierte a MP3 con carátula y etiquetas, e importa playlists completas
de Spotify desde un archivo CSV. Se puede usar desde el navegador o como app de Windows
independiente, lista para compartir.

## Funciones

- **Búsqueda por nombre o enlace:** escribe "artista canción" o pega un enlace de YouTube.
  El título y el artista se limpian automáticamente: se quitan "(Official Video)", "[Lyrics]" y
  similares, y se separa "Artista - Título".
- **MP3 con metadatos:** título, artista, álbum, año y carátula cuadrada incrustados (ID3v2.3),
  para que se vean bien en cualquier reproductor. MP4 hasta la mejor resolución disponible.
- **Playlists de Spotify (CSV):** importa exportaciones de Exportify, TuneMyMusic o Soundiiz.
  Busca cada canción eligiendo el video cuya duración coincide con la de Spotify y las descarga
  **en paralelo** (1 a 3 a la vez). Reanuda lotes, reutiliza archivos ya descargados y genera un ZIP.
- **Reproductor integrado:** escucha las descargas recientes con cola, barra para adelantar,
  teclas multimedia y barra espaciadora.
- **Interfaz con efecto vidrio** que toma su color de acento y su fondo de la carátula que suena.
- **App de escritorio para Windows:** ventana propia (WebView2), ffmpeg y Node.js incluidos,
  música en `Música\DreamMusic` y **actualización automática de yt-dlp** (descarga las wheels
  oficiales de PyPI verificando su SHA-256).

## Tecnologías

| Capa | Herramientas |
|---|---|
| Backend | Python 3, Flask, yt-dlp, ffmpeg, mutagen |
| Frontend | HTML, CSS y JavaScript sin frameworks (audio HTML5, Media Session API, canvas) |
| Escritorio | pywebview (WebView2), PyInstaller |

## Ejecutar desde el código

Requisitos: Python 3.10 o superior, [ffmpeg](https://www.gyan.dev/ffmpeg/builds/) y
[Node.js](https://nodejs.org) en el PATH (yt-dlp usa Node para resolver los desafíos de YouTube).

```bat
iniciar.bat
```

`iniciar.bat` instala las dependencias, actualiza yt-dlp y abre `http://127.0.0.1:5000`.
Las descargas se guardan en la carpeta `descargas/`.

## Compilar la app de escritorio

```bat
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt -r requirements-desktop.txt
```

1. Descarga `ffmpeg-release-essentials.zip` de [gyan.dev](https://www.gyan.dev/ffmpeg/builds/)
   y copia `bin\ffmpeg.exe` en `vendor\bin\`.
2. Ten Node.js instalado (se copia su `node.exe` automáticamente).
3. Compila:

```bat
.venv\Scripts\python build.py
```

El resultado queda en `dist\DreamMusic\DreamMusic.exe`, y `dist\DreamMusic-Windows.zip` es lo que se
comparte (unos 95 MB). Para probar la versión de escritorio sin compilar: `.venv\Scripts\python desktop.py`.

## Estructura

```
app.py              servidor Flask: búsqueda, descargas, lotes CSV, etiquetas ID3, reproductor
desktop.py          arranque como app de escritorio (ventana WebView2 + servidor interno)
updater.py          actualización automática de yt-dlp en la app empaquetada
build.py            empaquetado con PyInstaller y ZIP para compartir
templates/          interfaz (una sola página)
static/img/         íconos y logo
assets/             ícono de la app y banner
```

## Aviso

Proyecto personal y educativo. Descarga solo contenido que tengas derecho a guardar y respeta
los términos de servicio de las plataformas.

---

Hecho por **Sebastian Criollo**.

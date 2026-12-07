import os, re, sys, uuid, threading, csv, io, zipfile, shutil, subprocess, tempfile, hashlib, socket, urllib.request
import queue
from collections import Counter
from flask import Flask, render_template, request, jsonify, send_from_directory, send_file, abort
import yt_dlp
from mutagen.id3 import ID3, ID3NoHeaderError, APIC, TIT2, TPE1, TALB, TDRC

BASE = os.path.dirname(os.path.abspath(__file__))
FROZEN = getattr(sys, "frozen", False)                 # True dentro del .exe de escritorio
RES = getattr(sys, "_MEIPASS", BASE)                   # plantillas, estáticos y bin/ del .exe
DESKTOP = FROZEN or os.environ.get("DREAMMUSIC_DESKTOP") == "1"

def music_dir():
    """Carpeta Música real del usuario (puede estar movida, p. ej. a OneDrive)."""
    if sys.platform == "win32":
        try:
            import ctypes, uuid as _uuid
            guid = (ctypes.c_byte * 16)(*_uuid.UUID("4BD8D571-6D19-48D3-BE97-422220080E43").bytes_le)
            buf = ctypes.c_wchar_p()
            if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(buf)) == 0:
                path = buf.value
                ctypes.windll.ole32.CoTaskMemFree(buf)
                if path:
                    return path
        except Exception:
            pass
    return os.path.join(os.path.expanduser("~"), "Music")


# Dónde se guarda la música: en la app de escritorio, Música\DreamMusic del usuario;
# al ejecutar desde el código (iniciar.bat), la carpeta descargas/ del proyecto.
OUT = os.environ.get("DREAMMUSIC_DIR") or (
    os.path.join(music_dir(), "DreamMusic") if DESKTOP else os.path.join(BASE, "descargas"))
os.makedirs(OUT, exist_ok=True)

app = Flask(__name__, template_folder=os.path.join(RES, "templates"),
            static_folder=os.path.join(RES, "static"))
app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024  # CSV máx. 5 MB
jobs = {}     # descargas individuales: id -> estado
batches = {}  # importaciones de CSV: id -> lote

# ffmpeg y node incluidos en la app de escritorio (bin/); si no, los del sistema
BIN = os.path.join(RES, "bin")
FFMPEG = (os.path.join(BIN, "ffmpeg.exe") if os.path.isfile(os.path.join(BIN, "ffmpeg.exe"))
          else shutil.which("ffmpeg"))
NODE = os.path.join(BIN, "node.exe")
COMMON = {"quiet": True, "no_warnings": True, "noprogress": True,
          "js_runtimes": {"node": {"path": NODE} if os.path.isfile(NODE) else {}}}
if FFMPEG:
    COMMON["ffmpeg_location"] = FFMPEG

URL_RE = re.compile(r"^https?://(www\.|m\.|music\.)?(youtube\.com|youtu\.be)/", re.I)
MAX_TRACKS = 2000
MP3_QUALITIES = {"128", "192", "256", "320"}

# "(Official Video)", "[Lyrics]", "(Video Oficial)", "(Audio)"... se quitan del título
NOISE_RE = re.compile(
    r"\s*[\(\[【][^\)\]】]*\b(official|oficial|video|v[ií]deo|videoclip|audio|lyrics?|letras?|"
    r"visuali[sz]er|hd|4k|mv)\b[^\)\]】]*[\)\]】]", re.I)


def friendly_error(e):
    """Traduce los errores típicos de yt-dlp a algo que se entienda."""
    s = str(e).replace("ERROR: ", "").strip()
    low = s.lower()
    update = "Cierra la app y vuelve a abrir iniciar.bat para actualizar yt-dlp."
    if "sign in to confirm" in low or "not a bot" in low:
        return "YouTube pidió verificar que no eres un bot. Espera unos minutos. " + update
    if "private video" in low:
        return "Este video es privado."
    if "requested format is not available" in low or "http error 403" in low \
            or "unable to extract" in low or "nsig" in low or "signature" in low:
        return "YouTube cambió algo y yt-dlp necesita actualizarse. " + update
    if "video unavailable" in low or "is not available" in low:
        return "Este video no está disponible (borrado o bloqueado en tu país)."
    if "ffmpeg" in low and ("not found" in low or "not installed" in low):
        return "Falta ffmpeg en el equipo; sin él no se puede convertir a MP3."
    if "getaddrinfo" in low or "urlopen error" in low or "timed out" in low:
        return "Sin conexión a internet o YouTube no responde."
    return s[:300]


def safe_name(label, fallback="cancion"):
    """Nombre de archivo válido en Windows."""
    return re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", label).strip(" .")[:120] or fallback


def clean_title(s):
    s = NOISE_RE.sub("", s or "")
    s = re.sub(r"\s@[\w.]+", "", s)                 # menciones "@canal"
    parts = re.split(r"\s*[|｜]+\s*", s, maxsplit=1)
    if len(parts) == 2:
        # "Artista - Canción | Canal" -> se quita la cola; "Artista || Canción" -> "Artista - Canción"
        s = parts[0] if re.search(r"\s[-–—]\s", parts[0]) else f"{parts[0]} - {parts[1]}"
    return re.sub(r"\s{2,}", " ", s).strip(" -–—")


def clean_channel(s):
    s = re.sub(r"\s*-\s*Topic$", "", s or "", flags=re.I)
    return re.sub(r"\s*(VEVO|Official|Oficial)$", "", s, flags=re.I).strip()


def song_meta(info):
    """Título, artista, álbum y año a partir de la info de yt-dlp.
    Usa los datos de YouTube Music si existen; si no, separa "Artista - Título"."""
    title = info.get("track")
    artist = ", ".join(info.get("artists") or []) or info.get("artist") or ""
    if not (title and artist):
        raw = clean_title(info.get("title"))
        m = re.match(r"^(.+?)\s+[-–—]\s+(.+)$", raw)
        if m:
            artist, title = m.group(1).strip(), m.group(2).strip()
        else:
            title, artist = raw, clean_channel(info.get("uploader") or info.get("channel"))
    year = info.get("release_year") or (info.get("upload_date") or "")[:4]
    return {"title": clean_title(title) or info.get("title") or "Sin título",
            "artist": artist or "", "album": info.get("album") or "",
            "year": str(year or "")}


# ---------------------------------------------------------------- descarga individual
def run_job(job_id, url, fmt, quality, override=None):
    job = jobs[job_id]

    def hook(d):
        if d["status"] == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            if total:
                job["progress"] = round(d["downloaded_bytes"] / total * 100, 1)
        elif d["status"] == "finished":
            job["progress"] = 100
            job["status"] = "processing"

    opts = {
        **COMMON,
        "outtmpl": os.path.join(OUT, f"{job_id}_%(title).80s.%(ext)s"),
        "noplaylist": True,
        "progress_hooks": [hook],
    }
    if fmt == "mp3":
        opts["format"] = "bestaudio/best"
        opts["postprocessors"] = [{
            "key": "FFmpegExtractAudio",
            "preferredcodec": "mp3",
            "preferredquality": quality,
        }]
    else:
        h = f"[height<={quality}]" if quality != "best" else ""
        opts["format"] = (f"bestvideo{h}[ext=mp4]+bestaudio[ext=m4a]/"
                          f"bestvideo{h}+bestaudio/best{h}/best")
        opts["merge_output_format"] = "mp4"

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
        ext = "mp3" if fmt == "mp3" else "mp4"
        found = next((f for f in os.listdir(OUT)
                      if f.startswith(job_id) and f.endswith("." + ext)), None)
        if not found:
            job["status"] = "error"
            job["error"] = "No se encontró el archivo final."
            return
        meta = song_meta(info)
        if override and override.get("title"):
            meta.update(title=override["title"], artist=override.get("artist", ""))
        label = f'{meta["artist"]} - {meta["title"]}' if meta["artist"] else meta["title"]
        name = f"{job_id}_{re.sub(r' {2,}', ' ', safe_name(label))}.{ext}"   # "Artista - Título.mp3"
        try:
            os.replace(os.path.join(OUT, found), os.path.join(OUT, name))
        except OSError:
            name = found
        if fmt == "mp3":
            try:
                tag_mp3(os.path.join(OUT, name), meta, get_cover({}, info.get("id")))
            except Exception:
                pass                                    # sin etiquetas, pero el MP3 sirve
        job["file"] = name
        job["status"] = "done"
    except Exception as e:
        job["status"] = "error"
        job["error"] = friendly_error(e)


# ---------------------------------------------------------------- importación CSV (Spotify)
def _seconds(value, header):
    """Convierte la celda de duración (ms, segundos o m:ss) a segundos."""
    v = (value or "").strip()
    if not v:
        return 0
    try:
        if ":" in v:
            parts = [int(p) for p in v.split(":")]
            return parts[-1] + 60 * parts[-2] + (3600 * parts[-3] if len(parts) > 2 else 0)
        n = float(v)
        return int(n / 1000) if ("ms" in header or n >= 1000) else int(n)
    except ValueError:
        return 0


def parse_csv(raw):
    """Devuelve [{title, artist, duration}] a partir de un CSV exportado de Spotify
    (Exportify, TuneMyMusic, Soundiiz...). Detecta columnas por nombre."""
    text = raw.decode("utf-8-sig", errors="replace")
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    rows = [r for r in csv.reader(io.StringIO(text), dialect) if any(c.strip() for c in r)]
    if len(rows) < 2:
        return []
    header = [h.strip().lower() for h in rows[0]]

    def find(*names):
        for n in names:                      # primero coincidencia exacta
            if n in header:
                return header.index(n)
        for n in names:                      # luego "contiene"
            for i, h in enumerate(header):
                if n in h:
                    return i
        return None

    ti = find("track name", "track", "title", "song", "name")
    ai = find("artist name(s)", "artist name", "artist", "artists")
    di = find("duration (ms)", "duration_ms", "duration")
    ii = find("album image url", "image url", "image")
    li = find("album name", "album")
    if li == ii:
        li = None
    if ti is None:
        raise ValueError("No encontré la columna del título (Track Name) en el CSV.")

    tracks, seen = [], set()
    for r in rows[1:]:
        get = lambda i: r[i].strip() if i is not None and i < len(r) else ""
        title, artist = get(ti), get(ai).replace(";", ", ")
        key = (title.lower(), artist.lower())
        if not title or key in seen:
            continue
        seen.add(key)
        dur = _seconds(get(di), header[di]) if di is not None else 0
        image = get(ii)
        if not re.match(r"^https://([\w-]+\.)*scdn\.co/", image):   # solo portadas de Spotify
            image = ""
        tracks.append({"title": title, "artist": artist, "duration": dur,
                       "album": get(li), "image": image})
    return tracks


def pick_video(query, dur):
    """Busca en YouTube y prefiere el resultado cuya duración coincide con la de Spotify."""
    with yt_dlp.YoutubeDL({**COMMON, "extract_flat": True, "skip_download": True}) as ydl:
        res = ydl.extract_info(f"ytsearch5:{query}", download=False)
    entries = [e for e in (res or {}).get("entries", []) if e and e.get("id")]
    if not entries:
        return None
    if dur:
        for e in entries:
            d = e.get("duration")
            if d and abs(d - dur) <= max(8, dur * 0.06):
                return e
    return entries[0]


def _fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return r.read()


def _square(data):
    """Recorta al centro en cuadrado (las miniaturas de YouTube son 16:9) con ffmpeg."""
    ff = FFMPEG
    if not ff:
        return data
    with tempfile.TemporaryDirectory() as d:
        src, dst = os.path.join(d, "in.jpg"), os.path.join(d, "out.jpg")
        with open(src, "wb") as f:
            f.write(data)
        subprocess.run([ff, "-y", "-loglevel", "error", "-i", src, "-vf",
                        "crop='min(iw,ih)':'min(iw,ih)'", "-frames:v", "1", dst],
                       check=True, timeout=30)
        with open(dst, "rb") as f:
            return f.read()


def get_cover(t, video_id):
    """Portada del álbum de Spotify si el CSV la trae; si no, miniatura de YouTube recortada."""
    if t.get("image"):
        try:
            return _fetch(t["image"])
        except Exception:
            pass
    if not video_id:
        return None
    for name in ("maxresdefault", "mqdefault"):
        try:
            return _square(_fetch(f"https://i.ytimg.com/vi/{video_id}/{name}.jpg"))
        except Exception:
            continue
    return None


def tag_mp3(path, t, cover):
    """Escribe título, artista, álbum y carátula (ID3v2.3, compatible con casi todo)."""
    try:
        tags = ID3(path)
    except ID3NoHeaderError:
        tags = ID3()
    tags.delall("APIC")
    tags.add(TIT2(encoding=3, text=t["title"]))
    if t["artist"]:
        tags.add(TPE1(encoding=3, text=t["artist"]))
    if t.get("album"):
        tags.add(TALB(encoding=3, text=t["album"]))
    if t.get("year"):
        tags.add(TDRC(encoding=3, text=t["year"]))
    if cover:
        mime = "image/png" if cover[1:4] == b"PNG" else "image/jpeg"
        tags.add(APIC(encoding=3, mime=mime, type=3, desc="Cover", data=cover))
    tags.save(path, v2_version=3)


def has_cover(path):
    try:
        return any(k.startswith("APIC") for k in ID3(path))
    except Exception:
        return False


def find_existing(safe, folder):
    """Reutiliza un MP3 ya descargado (de esta carpeta o de lotes anteriores) sin bajarlo otra vez."""
    final = os.path.join(folder, safe + ".mp3")
    if os.path.exists(final):
        return final
    for d in os.listdir(OUT):
        other = os.path.join(OUT, d, safe + ".mp3")
        if os.path.isdir(os.path.join(OUT, d)) and os.path.exists(other):
            try:
                os.link(other, final)           # enlace duro: no duplica el espacio en disco
            except OSError:
                shutil.copy2(other, final)
            return final
    return None


MAX_WORKERS = 3          # descargas simultáneas como máximo (más hace que YouTube limite)


def run_batch(bid):
    """Reparte las canciones entre varios hilos que descargan en paralelo."""
    b = batches[bid]
    os.makedirs(b["folder"], exist_ok=True)
    pending = queue.Queue()
    for t in b["tracks"]:
        pending.put(t)
    name_locks, guard = {}, threading.Lock()

    def worker():
        while not b["cancel"]:
            try:
                t = pending.get_nowait()
            except queue.Empty:
                return
            process_track(b, t, name_locks, guard)

    workers = [threading.Thread(target=worker, daemon=True) for _ in range(b["workers"])]
    for w in workers:
        w.start()
    for w in workers:
        w.join()

    for t in b["tracks"]:
        if t["status"] == "pending":
            t["status"] = "cancelled"
    b["running"] = False


def process_track(b, t, name_locks, guard):
    folder = b["folder"]
    label = f'{t["artist"]} - {t["title"]}' if t["artist"] else t["title"]
    safe = safe_name(label)
    final = os.path.join(folder, safe + ".mp3")
    with guard:                                 # dos filas con el mismo nombre de archivo
        lock = name_locks.setdefault(safe.lower(), threading.Lock())
    with lock:                                  # no se escriben a la vez
        try:
            if find_existing(safe, folder):                 # reanudar: ya estaba descargada
                if not has_cover(final):                    # solo le falta la carátula
                    t["status"] = "processing"
                    vid = None
                    if not t.get("image"):
                        v = pick_video(f"{label} audio", t["duration"])
                        vid = v and v["id"]
                    tag_mp3(final, t, get_cover(t, vid))
                t.update(status="done", progress=100, file=safe + ".mp3")
                return

            t["status"] = "searching"
            video = pick_video(f"{label} audio", t["duration"])
            if not video:
                raise RuntimeError("No se encontró en YouTube.")

            def hook(d, t=t):
                if d["status"] == "downloading":
                    total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                    if total:
                        t["progress"] = round(d["downloaded_bytes"] / total * 100, 1)
                elif d["status"] == "finished":
                    t["progress"], t["status"] = 100, "processing"

            t["status"], t["progress"] = "downloading", 0
            opts = {
                **COMMON,
                "format": "bestaudio/best",
                "outtmpl": os.path.join(folder, safe.replace("%", "%%") + ".%(ext)s"),
                "noplaylist": True,
                "progress_hooks": [hook],
                "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3",
                                    "preferredquality": b["quality"]}],
            }
            with yt_dlp.YoutubeDL(opts) as ydl:
                ydl.download([f"https://www.youtube.com/watch?v={video['id']}"])
            if not os.path.exists(final):
                raise RuntimeError("No se generó el archivo MP3.")
            try:
                tag_mp3(final, t, get_cover(t, video["id"]))
            except Exception:
                pass                                        # sin portada, pero el MP3 sirve
            t.update(status="done", progress=100, file=safe + ".mp3")
        except Exception as e:
            t["status"] = "error"
            t["error"] = friendly_error(e)[:200]


# ---------------------------------------------------------------- rutas
@app.get("/")
def index():
    return render_template("index.html", ytdlp=yt_dlp.version.__version__, desktop=DESKTOP)


@app.get("/api/version")
def version():
    """Versión de yt-dlp en uso y si hay una actualización descargada esperando reinicio."""
    pending = ""
    try:
        import updater
        pending = updater.pending_version() or ""
    except Exception:
        pass
    return jsonify(ytdlp=yt_dlp.version.__version__, pending=pending)


@app.post("/api/reveal")
def reveal():
    """Abre el Explorador con el archivo seleccionado (app de escritorio)."""
    p = _inside_out(str((request.json or {}).get("path", "")))
    try:
        if sys.platform == "win32":
            subprocess.Popen(["explorer", "/select,", os.path.normpath(p)])
        else:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", os.path.dirname(p)])
        return jsonify(ok=True)
    except Exception as e:
        return jsonify(error=f"No se pudo abrir el Explorador: {e}"[:200]), 500


@app.get("/api/search")
def search():
    """Busca por nombre en YouTube (resultados rápidos, sin descargar nada)."""
    q = request.args.get("q", "").strip()[:200]
    if not q:
        return jsonify(error="Escribe qué quieres buscar."), 400
    try:
        with yt_dlp.YoutubeDL({**COMMON, "extract_flat": True, "skip_download": True}) as ydl:
            res = ydl.extract_info(f"ytsearch12:{q}", download=False)
    except Exception as e:
        return jsonify(error=friendly_error(e)), 400
    items = []
    for e in (res or {}).get("entries") or []:
        if not e or not e.get("id") or e.get("ie_key") not in (None, "Youtube") \
                or e.get("live_status") in ("is_live", "is_upcoming"):
            continue                                    # canales, playlists y directos no
        meta = song_meta(e)
        items.append({"id": e["id"], "title": meta["title"], "raw": e.get("title") or "",
                      "artist": meta["artist"] or clean_channel(e.get("channel")),
                      "duration": e.get("duration") or 0,
                      "thumb": f"https://i.ytimg.com/vi/{e['id']}/mqdefault.jpg"})

    # Algunos canales de letras ponen "Canción - Artista". Si el "título" es un artista que
    # se repite en los demás resultados y el "artista" no, están al revés: se intercambian.
    split = lambda s: [a for a in re.split(r",\s*|\s+(?:x|&|y|ft\.?|feat\.?)\s+", s.lower()) if a]
    seen = Counter(a for it in items for a in split(it["artist"]))
    for it in items:
        if re.search(r"\s[-–—]\s", it["raw"]) and split(it["title"]) \
                and all(seen[a] >= 2 for a in split(it["title"])) \
                and all(seen[a] < 2 for a in split(it["artist"])):
            it["title"], it["artist"] = it["artist"], it["title"]
    return jsonify(items=items)


@app.post("/api/info")
def info():
    url = (request.json or {}).get("url", "").strip()
    if not URL_RE.match(url):
        return jsonify(error="Pega un enlace válido de YouTube."), 400
    try:
        with yt_dlp.YoutubeDL({**COMMON, "noplaylist": True}) as ydl:
            d = ydl.extract_info(url, download=False)
        heights = sorted({f["height"] for f in d.get("formats", [])
                          if f.get("height") and f.get("vcodec") != "none"
                          and f["height"] >= 144}, reverse=True)
        meta = song_meta(d)
        return jsonify(title=d.get("title"), thumbnail=d.get("thumbnail"), heights=heights,
                       channel=d.get("uploader"), duration=d.get("duration") or 0,
                       track=meta["title"], artist=meta["artist"])
    except Exception as e:
        return jsonify(error=friendly_error(e)), 400


@app.post("/api/download")
def download():
    data = request.json or {}
    url, fmt = data.get("url", "").strip(), data.get("format", "mp3")
    quality = str(data.get("quality", ""))
    ok_q = (MP3_QUALITIES if fmt == "mp3"
            else {"best"} | {str(h) for h in range(100, 4400)})
    if not URL_RE.match(url) or fmt not in ("mp3", "mp4") or quality not in ok_q:
        return jsonify(error="Datos inválidos."), 400
    # título y artista tal como se ven en la vista previa (para las etiquetas y el nombre)
    override = {k: str(data.get(k) or "").strip()[:200] for k in ("title", "artist")}
    job_id = uuid.uuid4().hex[:10]
    jobs[job_id] = {"status": "downloading", "progress": 0}
    threading.Thread(target=run_job, args=(job_id, url, fmt, quality, override), daemon=True).start()
    return jsonify(id=job_id)


@app.get("/api/status/<job_id>")
def status(job_id):
    return jsonify(jobs.get(job_id, {"status": "error", "error": "Trabajo no encontrado"}))


@app.get("/file/<path:name>")
def file(name):
    return send_from_directory(OUT, name, as_attachment=True,
                               download_name=name.split("_", 1)[-1])


@app.post("/api/csv")
def upload_csv():
    f = request.files.get("file")
    if not f or not f.filename:
        return jsonify(error="Selecciona un archivo CSV."), 400
    raw = f.read()
    try:
        tracks = parse_csv(raw)
    except ValueError as e:
        return jsonify(error=str(e)), 400
    if not tracks:
        return jsonify(error="El CSV no tiene canciones."), 400
    if len(tracks) > MAX_TRACKS:
        return jsonify(error=f"Máximo {MAX_TRACKS} canciones por archivo."), 400
    bid = uuid.uuid4().hex[:10]
    batches[bid] = {
        "folder": os.path.join(OUT, "csv_" + hashlib.sha1(raw).hexdigest()[:10]),
        "running": False, "cancel": False, "quality": "192",
        "tracks": [{**t, "status": "pending", "progress": 0} for t in tracks],
    }
    return jsonify(id=bid, tracks=tracks)


@app.post("/api/batch/<bid>/start")
def batch_start(bid):
    b = batches.get(bid)
    if not b:
        return jsonify(error="Lote no encontrado."), 404
    if b["running"]:
        return jsonify(error="Ya se está descargando."), 409
    data = request.json or {}
    quality = str(data.get("quality", "192"))
    if quality not in MP3_QUALITIES:
        return jsonify(error="Calidad inválida."), 400
    try:
        workers = min(MAX_WORKERS, max(1, int(data.get("workers", 2))))
    except (TypeError, ValueError):
        workers = 2
    b.update(quality=quality, workers=workers, cancel=False, running=True)
    for t in b["tracks"]:                      # reintenta errores y canceladas
        if t["status"] in ("error", "cancelled"):
            t.update(status="pending", progress=0)
            t.pop("error", None)
    threading.Thread(target=run_batch, args=(bid,), daemon=True).start()
    return jsonify(ok=True)


@app.post("/api/batch/<bid>/cancel")
def batch_cancel(bid):
    b = batches.get(bid)
    if not b:
        return jsonify(error="Lote no encontrado."), 404
    b["cancel"] = True
    return jsonify(ok=True)


@app.get("/api/batch/<bid>")
def batch_status(bid):
    b = batches.get(bid)
    if not b:
        return jsonify(error="Lote no encontrado."), 404
    return jsonify(running=b["running"], tracks=[
        {"s": t["status"], "p": t.get("progress", 0), "e": t.get("error", ""),
         # ruta dentro de descargas/ para reproducirla en la app
         "f": os.path.relpath(os.path.join(b["folder"], t["file"]), OUT).replace(os.sep, "/")
              if t.get("file") else ""}
        for t in b["tracks"]])


@app.get("/api/batch/<bid>/file/<int:i>")
def batch_file(bid, i):
    b = batches.get(bid)
    if not b or not 0 <= i < len(b["tracks"]) or not b["tracks"][i].get("file"):
        return jsonify(error="Archivo no disponible."), 404
    return send_from_directory(b["folder"], b["tracks"][i]["file"], as_attachment=True)


@app.get("/api/batch/<bid>/zip")
def batch_zip(bid):
    b = batches.get(bid)
    files = [t["file"] for t in (b or {}).get("tracks", []) if t.get("file")]
    if not files:
        return jsonify(error="Aún no hay canciones descargadas."), 404
    path = os.path.join(OUT, f"{bid}.zip")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED) as z:  # mp3 ya está comprimido
        for name in files:
            z.write(os.path.join(b["folder"], name), name)
    return send_file(path, as_attachment=True, download_name="spotify-musica.zip")


# ---------------------------------------------------------------- descargas recientes
JOB_PREFIX_RE = re.compile(r"^[0-9a-f]{10}_")
PARTIAL_RE = re.compile(r"\.(f\d+|temp|part)\.mp[34]$", re.I)   # archivos a medio bajar


def display_name(fname):
    return JOB_PREFIX_RE.sub("", os.path.splitext(fname)[0])


def _inside_out(rel):
    """Ruta dentro de descargas/ o 404 (evita salir de la carpeta con ../)."""
    root = os.path.realpath(OUT)
    p = os.path.realpath(os.path.join(OUT, rel))
    if not p.startswith(root + os.sep) or not os.path.isfile(p):
        abort(404)
    return p


@app.get("/api/recent")
def recent():
    found = []
    for root, _, files in os.walk(OUT):
        for f in files:
            if f.lower().endswith((".mp3", ".mp4")) and not PARTIAL_RE.search(f):
                p = os.path.join(root, f)
                try:
                    found.append((os.path.getmtime(p), p))
                except OSError:
                    pass
    found.sort(reverse=True)
    items, seen = [], set()
    for _, p in found:
        name = display_name(os.path.basename(p))
        if name.lower() in seen:                     # los lotes CSV comparten archivos
            continue
        seen.add(name.lower())
        m = re.match(r"^(.+?) - (.+)$", name)
        artist, title = m.groups() if m else ("", name)
        cover = False
        if p.lower().endswith(".mp3"):
            try:
                tags = ID3(p)
                title = str(tags.get("TIT2") or title)
                artist = str(tags.get("TPE1") or artist)
                cover = any(k.startswith("APIC") for k in tags)
            except Exception:
                pass
        items.append({"path": os.path.relpath(p, OUT).replace(os.sep, "/"),
                      "title": title, "artist": artist, "cover": cover,
                      "kind": os.path.splitext(p)[1][1:].lower()})
        if len(items) >= 12:
            break
    return jsonify(items=items)


@app.get("/api/recent/cover/<path:rel>")
def recent_cover(rel):
    try:
        tags = ID3(_inside_out(rel))
        pic = next(v for k, v in tags.items() if k.startswith("APIC"))
    except Exception:                                   # sin etiquetas o sin carátula
        abort(404)
    return send_file(io.BytesIO(pic.data), mimetype=pic.mime or "image/jpeg", max_age=3600)


@app.get("/api/recent/file/<path:rel>")
def recent_file(rel):
    p = _inside_out(rel)
    return send_file(p, as_attachment=True,
                     download_name=display_name(os.path.basename(p)) + os.path.splitext(p)[1])


@app.get("/api/recent/stream/<path:rel>")
def recent_stream(rel):
    """Para el reproductor: admite peticiones por rangos, así se puede adelantar."""
    return send_file(_inside_out(rel), conditional=True)


@app.post("/api/open-folder")
def open_folder():
    try:
        if sys.platform == "win32":
            os.startfile(OUT)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", OUT])
        else:
            subprocess.Popen(["xdg-open", OUT])
        return jsonify(ok=True)
    except Exception as e:
        return jsonify(error=f"No se pudo abrir la carpeta: {e}"[:200]), 500


# Proxy de portadas: el navegador solo puede leer los colores de una imagen del mismo origen
IMG_HOST_RE = re.compile(
    r"^https://([\w-]+\.)*(ytimg\.com|ggpht\.com|googleusercontent\.com|scdn\.co)/", re.I)


@app.get("/api/img")
def img_proxy():
    u = request.args.get("u", "")
    if not IMG_HOST_RE.match(u):
        abort(400)
    try:
        data = _fetch(u)
    except Exception:
        abort(404)
    mime = ("image/png" if data[1:4] == b"PNG" else
            "image/webp" if data[8:12] == b"WEBP" else "image/jpeg")
    return send_file(io.BytesIO(data), mimetype=mime, max_age=86400)


if __name__ == "__main__":
    with socket.socket() as probe:
        if probe.connect_ex(("127.0.0.1", 5000)) == 0:
            print("Ya hay un servidor usando el puerto 5000. Ciérralo antes de abrir otro.")
            sys.exit(1)
    app.run(host="127.0.0.1", port=5000, debug=False)

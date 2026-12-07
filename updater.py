"""Mantiene yt-dlp al día en la app de escritorio.

Dentro del .exe no se puede usar pip, así que:
  1. En segundo plano (como mucho una vez al día) se consulta PyPI.
  2. Si hay una versión nueva de yt-dlp, se bajan sus "wheels" oficiales (yt-dlp y
     yt-dlp-ejs), se comprueba su SHA-256 y se guardan en %LOCALAPPDATA%\\DreamMusic.
  3. Al abrir la app la próxima vez, use_updated() hace que Python cargue esa copia
     en lugar de la incluida en el .exe. Si fallara, se vuelve a la incluida.
"""
import hashlib, importlib.machinery, json, os, re, shutil, sys, time, urllib.request

DATA = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "DreamMusic")
UPD = os.path.join(DATA, "yt-dlp")
STATE = os.path.join(UPD, "state.json")
PACKAGES = {"yt_dlp": "yt-dlp", "yt_dlp_ejs": "yt-dlp-ejs"}   # módulo -> proyecto en PyPI
CHECK_EVERY = 24 * 3600

_loaded_from_update = None


def _vtuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", v or "0"))


def _read_state():
    try:
        with open(STATE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _write_state(st):
    os.makedirs(UPD, exist_ok=True)
    tmp = STATE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f)
    os.replace(tmp, STATE)


def _bundled_version():
    """Versión de yt-dlp incluida en el .exe (la anota build.py) sin tener que importarlo."""
    res = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    try:
        with open(os.path.join(res, "build_info.json"), encoding="utf-8") as f:
            return json.load(f)["yt_dlp"]
    except Exception:
        import yt_dlp.version
        return yt_dlp.version.__version__


class _Finder(importlib.machinery.PathFinder):
    """Busca yt_dlp / yt_dlp_ejs primero en las wheels actualizadas."""
    roots = {}

    @classmethod
    def find_spec(cls, name, path=None, target=None):
        top = name.partition(".")[0]
        if top not in cls.roots:
            return None
        return importlib.machinery.PathFinder.find_spec(name, path or [cls.roots[top]], target)


def use_updated():
    """Llamar ANTES de importar yt_dlp. Activa la copia actualizada si existe y es más nueva."""
    global _loaded_from_update
    st = _read_state()
    wheels = st.get("installed") or {}
    if not wheels or not all(os.path.isfile(p) for p in wheels.values()):
        return
    if _vtuple(st.get("version")) <= _vtuple(_bundled_version()):
        return
    for mod in [m for m in sys.modules if m.partition(".")[0] in PACKAGES]:
        del sys.modules[mod]
    _Finder.roots = {mod: wheels[mod] for mod in wheels}
    sys.meta_path.insert(0, _Finder)
    try:
        import yt_dlp                                 # noqa: F401  (comprueba que carga)
        _loaded_from_update = st.get("version")
    except Exception:
        sys.meta_path.remove(_Finder)                 # copia dañada: se vuelve a la incluida
        for mod in [m for m in sys.modules if m.partition(".")[0] in PACKAGES]:
            del sys.modules[mod]
        _write_state({**st, "installed": {}})


def pending_version():
    """Versión descargada que se activará al reiniciar (o None)."""
    st = _read_state()
    v = st.get("version")
    import yt_dlp.version as cur
    return v if v and st.get("installed") and _vtuple(v) > _vtuple(cur.__version__) else None


def _get(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": "DreamMusic-updater"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _wheel_info(project, version=None):
    meta = json.loads(_get(f"https://pypi.org/pypi/{project}/{version + '/' if version else ''}json"))
    for f in meta["urls"]:
        if f["packagetype"] == "bdist_wheel" and f["filename"].endswith("-py3-none-any.whl"):
            return meta["info"], f
    raise RuntimeError(f"No hay wheel universal de {project}")


def _download_wheel(f, dest_dir):
    data = _get(f["url"], timeout=120)
    if hashlib.sha256(data).hexdigest() != f["digests"]["sha256"]:
        raise RuntimeError("La descarga no coincide con el SHA-256 publicado")
    path = os.path.join(dest_dir, f["filename"])
    with open(path, "wb") as out:
        out.write(data)
    return path


def check(force=False):
    """Busca y descarga una versión nueva. Devuelve la versión descargada o None."""
    st = _read_state()
    if not force and time.time() - st.get("checked", 0) < CHECK_EVERY:
        return None
    st["checked"] = time.time()
    _write_state(st)

    import yt_dlp.version as cur
    info, wheel = _wheel_info("yt-dlp")
    latest = info["version"]
    if _vtuple(latest) <= max(_vtuple(cur.__version__), _vtuple(st.get("version") if st.get("installed") else "0")):
        return None

    dest = os.path.join(UPD, latest)
    os.makedirs(dest, exist_ok=True)
    installed = {"yt_dlp": _download_wheel(wheel, dest)}
    # yt-dlp-ejs: la versión exacta que pide esta versión de yt-dlp
    ejs_ver = next((m.group(1) for r in info.get("requires_dist") or []
                    if (m := re.match(r"yt-dlp-ejs\s*==\s*([\w.]+)", r))), None)
    _, ejs_wheel = _wheel_info("yt-dlp-ejs", ejs_ver)
    installed["yt_dlp_ejs"] = _download_wheel(ejs_wheel, dest)

    _write_state({"checked": st["checked"], "version": latest, "installed": installed})
    # borra versiones viejas descargadas
    for d in os.listdir(UPD):
        full = os.path.join(UPD, d)
        if os.path.isdir(full) and d not in (latest, _loaded_from_update):
            shutil.rmtree(full, ignore_errors=True)
    return latest


def check_in_background():
    try:
        check()
    except Exception:
        pass                                          # sin internet, PyPI caído...: otra vez será

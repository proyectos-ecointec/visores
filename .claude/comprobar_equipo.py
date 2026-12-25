#!/usr/bin/env python3
"""Comprobación de equipo y de sincronización con GitHub. Sin coste de tokens. Nunca falla (código 0).

  comprobar_equipo.py           Al iniciar sesión (hook SessionStart). Informe breve + registro automático del equipo.
  comprobar_equipo.py --parar   Al terminar cada respuesta (hook Stop). Silencioso: sube los commits locales pendientes.

Qué hace (solo biblioteca estándar; el mismo fichero en todos los repositorios):
  1. git fetch y comparación con origin/<rama>: commits por bajar, commits sin subir, cambios sin confirmar,
     stash y ramas remotas con trabajo aún no integrado en main. Si la copia va por detrás, está en `main` y no tiene
     nada pendiente (ni cambios, ni commits sin subir), la actualiza sola en avance rápido (25/12/2026). En cualquier
     otro caso solo avisa y el pull lo hace Claude. Nunca hace commit en la rama de trabajo.
  2. Equipo actual frente al último registrado. El registro vive en la rama remota `estado-equipo` (un commit por
     cambio de equipo, sin tocar el árbol de trabajo ni `main`) y se actualiza solo: no hay paso manual de cierre.
  3. Lo que NO viaja por git y hace falta para trabajar, según .claude/requisitos_locales.json.
  4. En Windows, aplica una vez la configuración global de git (pull.ff only, fetch.prune, rebase.autoStash) solo
     donde esté sin definir; no pisa valores existentes.
  --parar: si hay commits locales sin subir y la rama es fast-forward, hace `git push` (sin --force). Además guarda una
           instantánea del trabajo sin confirmar en la rama remota `wip/<equipo>` (sin tocar el árbol de trabajo ni el
           índice, sin --force, sin tokens); el siguiente equipo la ve y Claude puede recuperarla.
  Sesiones en la nube (CLAUDE_CODE_REMOTE=true): solo comprueba la sincronización con GitHub; no registra equipo,
  no revisa requisitos locales y no toca la configuración de git. Desde el 25/12/2026 sí guarda lo no confirmado, en
  `wip/nube-<sesión>`, y los commits que no se puedan subir a su rama, en `nube/<sesión>`: la máquina se recicla.
  Relevo entre sesiones (25/12/2026), para pasar de local a la nube, o de un equipo a otro, sin avisar:
  --mensaje  Al enviar un mensaje (UserPromptSubmit): baja lo nuevo y muestra qué se estaba haciendo en otro sitio.
  --avance   Tras cada acción (PostToolUse, en segundo plano, máximo cada 90 s): guarda el trabajo a medias.
  --parar    Además, al terminar o interrumpir, guarda las últimas peticiones y la última respuesta.
             Van a la rama `relevo/<equipo>` del propio repositorio privado, con DNI, teléfonos, cuentas y claves
             reconocibles ocultos. Con el archivo .claude/relevo_sin_texto no se guarda ningún texto de la conversación.
  Repositorios públicos (existe .claude/repositorio_publico): ni registro de equipo ni instantáneas, que serían visibles.
"""
import datetime as dt
import glob
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
LOCAL = RAIZ / ".claude" / "equipo_local.json"      # ignorado por git: equipos ya verificados en este disco
REQ = RAIZ / ".claude" / "requisitos_locales.json"
RAMA_REG = "estado-equipo"
HORAS_REFRESCO = 3
NUBE = os.environ.get("CLAUDE_CODE_REMOTE", "").strip().lower() == "true"
PUBLICO = (RAIZ / ".claude" / "repositorio_publico").exists()
SIN_TEXTO = (RAIZ / ".claude" / "relevo_sin_texto").exists()
OCULTAR = [(re.compile(p, re.I), c) for p, c in [
    (r"\b(?:\d{8}|[XYZ]\d{7})[ .-]?[A-Z]\b|\b\d{1,2}\.\d{3}\.\d{3}[ .-]?[A-Z]\b", "[DNI oculto]"),
    (r"\b[A-Z]{2}\d{2}(?:[ -]?\d{4}){5}\b|\b(?:\d{4}[ -]?){3}\d{4}\b", "[cuenta o tarjeta oculta]"),
    (r"(?<![\w/.-])(?:\+34[ .-]?)?[6789]\d{2}(?:[ .-]?\d{3}){2}(?![\w-])|(?<![\w/.-])[6789]\d{2}(?:[ .-]\d{2}){3}(?![\w-])", "[teléfono oculto]"),
    (r"\b(?:gh[opusr]_|github_pat_|sk-|xox[a-z]-|AIza|ya29\.|AKIA)[\w.-]{8,}|\beyJ[\w-]+\.[\w-]+\.[\w-]*", "[clave oculta]"),
    (r"((?:contraseñ\w*|password|passwd|clave|token|secret\w*|api[ _-]?key|app_password)\s*(?:es|is|:|=)\s*)\S+(?:(?: \w{4}){2,5}\b)?", r"\1[oculto]"),
    (r"\b(?=[\w+/-]*\d)(?=[\w+/-]*[A-Za-z])(?![0-9a-f]{7,40}\b)[A-Za-z0-9+_-]{32,}={0,2}", "[cadena larga oculta]"),
]]
MAX_WIP = 2_000_000   # bytes: los archivos nuevos mayores no entran en la instantánea
EXCLUIR_WIP = re.compile(r"(^|/)((reports|informes|data)/.*|.*\.local(\.|$).*|\.env.*|.*\.(key|pem|pfx|p12|db|sqlite3?|qgz|qgs~|gpkg|zip|rar|7z)|.*(token|secret|credencial|password).*)$", re.I)
CONFIG_GLOBAL = {"pull.ff": "only", "fetch.prune": "true", "rebase.autoStash": "true"}


def git(*args, t=25, entrada=None, glob_cfg=False, env_extra=None):
    cmd = ["git"] + ([] if glob_cfg else ["-C", str(RAIZ)]) + list(args)
    env = dict(os.environ, GCM_INTERACTIVE="never", GIT_TERMINAL_PROMPT="0", GIT_AUTHOR_NAME="comprobar_equipo", GIT_AUTHOR_EMAIL="noreply@anthropic.com",
               GIT_COMMITTER_NAME="comprobar_equipo", GIT_COMMITTER_EMAIL="noreply@anthropic.com")
    if env_extra:
        env.update(env_extra)
    try:
        # Bytes en ambos sentidos: con text=True, Windows convertiría \n en \r\n y corrompería los nombres de `git mktree`.
        r = subprocess.run(cmd, capture_output=True, timeout=t, env=env,
                           input=entrada.encode("utf-8") if entrada is not None else None)
        return r.returncode, r.stdout.decode("utf-8", "replace").strip()
    except Exception as e:  # git ausente, tiempo agotado...
        return 1, str(e)


def leer_json(ruta, defecto):
    try:
        return json.loads(Path(ruta).read_text(encoding="utf-8"))
    except Exception:
        return defecto


def existe(cand):
    cand = os.path.expandvars(os.path.expanduser(cand))
    if "%" in cand or cand.startswith("$"):  # variable de entorno sin definir
        return False
    p = Path(cand)
    if not p.is_absolute():
        p = RAIZ / p
    return bool(glob.glob(str(p), recursive=True)) if any(c in cand for c in "*?[") else p.exists()


def comprobar_requisitos():
    faltan = []
    for r in leer_json(REQ, []):
        if r.get("ambito") == "windows" and os.name != "nt":
            continue
        if "comando" in r:
            ok, nombre = shutil.which(r["comando"]) is not None, r["comando"]
        else:
            ok, nombre = any(existe(c) for c in [r["ruta"]] + r.get("alternativas", [])), r["ruta"]
        if not ok:
            nivel = "FALTA (crítico)" if r.get("critico") else "falta"
            faltan.append(f"  - {nivel}: {nombre}. {r.get('nota', '')}".rstrip())
    return faltan


def leer_registro():
    rc, txt = git("show", f"origin/{RAMA_REG}:equipo.json")
    try:
        return json.loads(txt) if rc == 0 else {}
    except Exception:
        return {}


def escribir_registro(equipo):
    """Crea un commit en la rama estado-equipo con fontanería de git (no toca el árbol de trabajo) y lo sube."""
    datos = {"equipo": equipo, "fecha": dt.datetime.now().astimezone().isoformat(timespec="minutes")}
    rc, blob = git("hash-object", "-w", "--stdin", entrada=json.dumps(datos, ensure_ascii=False) + "\n")
    if rc:
        return False
    rc, arbol = git("mktree", entrada=f"100644 blob {blob}\tequipo.json\n")
    if rc:
        return False
    padre = git("rev-parse", "--verify", "--quiet", f"origin/{RAMA_REG}")
    args = ["commit-tree", arbol, "-m", f"equipo {equipo} {datos['fecha']}"] + (["-p", padre[1]] if padre[0] == 0 else [])
    rc, commit = git(*args)
    if rc:
        return False
    return git("push", "-q", "origin", f"{commit}:refs/heads/{RAMA_REG}", t=40)[0] == 0


def configurar_git_global():
    hechos = []
    if os.name != "nt":
        return hechos
    for k, v in CONFIG_GLOBAL.items():
        if not git("config", "--global", "--get", k, glob_cfg=True)[1]:
            if git("config", "--global", k, v, glob_cfg=True)[0] == 0:
                hechos.append(f"{k}={v}")
    return hechos


def nombre_equipo():
    if not NUBE:
        return socket.gethostname()
    sesion = os.environ.get("CLAUDE_CODE_REMOTE_SESSION_ID", "").strip() or socket.gethostname()
    return "nube-" + re.sub(r"[^A-Za-z0-9-]", "", sesion)[-12:]


def nombre_wip(equipo):
    return "wip/" + re.sub(r"[^A-Za-z0-9._-]", "_", equipo)


def guardar_wip(equipo):
    """Instantánea del trabajo sin confirmar en origin/wip/<equipo>. Usa un índice temporal: no toca ni el índice ni
    el árbol de trabajo. Encadena sobre la punta anterior de la rama (nunca --force). Si no hay cambios, deja un
    commit «limpio» para que otros equipos dejen de avisar. Devuelve las referencias que hay que subir."""
    rc, head = git("rev-parse", "--verify", "--quiet", "HEAD")
    if rc:
        return []
    rama = nombre_wip(equipo)
    rc, gd = git("rev-parse", "--absolute-git-dir")
    if rc:
        return []
    rc, lista = git("ls-files", "-m", "-o", "--exclude-standard", "-z")
    rutas = [x for x in lista.split("\0") if x.strip()] if rc == 0 else []
    incluir = []
    for r in rutas:
        f = RAIZ / r
        if f.exists():
            if EXCLUIR_WIP.search(r.replace("\\", "/")) or f.stat().st_size > MAX_WIP:
                continue
        incluir.append(r)
    rc, arbol_head = git("rev-parse", "HEAD^{tree}")
    if rc:
        return []
    arbol, sucio = arbol_head, False
    if incluir:
        idx = os.path.join(gd, f"wip_index_tmp_{os.getpid()}")
        env = {"GIT_INDEX_FILE": idx}
        try:
            if git("read-tree", "HEAD", env_extra=env)[0] == 0 and \
               git("update-index", "--add", "--remove", "-z", "--stdin", entrada="\0".join(incluir) + "\0", env_extra=env)[0] == 0:
                rc, t = git("write-tree", env_extra=env)
                if rc == 0:
                    arbol, sucio = t, t != arbol_head
        finally:
            try:
                os.remove(idx)
            except OSError:
                pass
    if NUBE:  # el clon de la nube puede no traer esta rama
        git("fetch", "-q", "origin", f"+refs/heads/{rama}:refs/remotes/origin/{rama}")
    rc, punta = git("rev-parse", "--verify", "--quiet", f"origin/{rama}")
    if rc == 0:
        rc2, arbol_punta = git("rev-parse", f"{punta}^{{tree}}")
        rc3, asunto = git("log", "-1", "--format=%s", punta)
        if rc2 == 0 and arbol_punta == arbol and asunto.startswith("wip " if sucio else "limpio "):
            return []   # nada nuevo que guardar
    elif not sucio:
        return []       # nunca hubo instantánea y no hay nada que guardar
    msg = f"{'wip' if sucio else 'limpio'} {equipo} base {head}"
    args = ["commit-tree", arbol, "-m", msg] + (["-p", punta] if rc == 0 else [])
    rc, commit = git(*args)
    return [f"{commit}:refs/heads/{rama}"] if rc == 0 else []


def avisos_wip(equipo, hay_cambios_locales):
    """Instantáneas de trabajo sin confirmar guardadas por otros equipos (o por este si el disco está limpio)."""
    avisos = []
    rc, out = git("for-each-ref", "refs/remotes/origin/wip/", "--format=%(refname:short)\x1f%(subject)\x1f%(committerdate:unix)")
    if rc or not out:
        return avisos
    rc, fh = git("log", "-1", "--format=%ct", "HEAD")
    fecha_head = int(fh) if rc == 0 and fh.isdigit() else 0
    propia = f"origin/{nombre_wip(equipo)}"
    for linea in out.splitlines():
        try:
            ref, asunto, fecha = linea.split("\x1f")
            fecha = int(fecha)
        except ValueError:
            continue
        if not asunto.startswith("wip "):
            continue
        if ref == propia and hay_cambios_locales:
            continue
        if fecha <= fecha_head:
            continue   # el trabajo ya se confirmó después de esa instantánea (heurística por fecha)
        m = re.search(r"base ([0-9a-f]{7,40})", asunto)
        base = m.group(1) if m else "<base>"
        n = ""
        if m:
            rc, nom = git("diff", "--name-only", base, ref)
            if rc == 0:
                n = f" ({len([x for x in nom.splitlines() if x.strip()])} archivo(s))"
        cuando = dt.datetime.fromtimestamp(fecha).astimezone().isoformat(timespec="minutes")
        avisos.append(f"TRABAJO SIN CONFIRMAR guardado desde otro disco o sesión: {ref}{n}, {cuando}. Si continúas ese trabajo: "
                      f"`git diff --stat {base} {ref}` y recuperar solo lo necesario con `git checkout {ref} -- <ruta>` "
                      "(sin pisar cambios locales distintos). Se apaga solo al confirmar ese trabajo.")
    return avisos


def parar(ent):
    rama = git("rev-parse", "--abbrev-ref", "HEAD")[1]
    rc, cnt = git("rev-list", "--left-right", "--count", f"HEAD...origin/{rama}")
    if rc == 0:
        ahead, behind = (int(x) for x in cnt.split())
        if ahead and not behind:
            git("push", "-q", "origin", "HEAD", t=60)
    if NUBE and not PUBLICO:
        # Commits que no están en ninguna rama de GitHub (rama nueva, main divergida o push rechazado): copia aparte.
        git("fetch", "-q", "origin")
        rc, sueltos = git("rev-list", "--count", "HEAD", "--not", "--remotes=origin")
        if rc == 0 and sueltos.isdigit() and int(sueltos):
            destino = f"refs/heads/nube/{nombre_equipo()[5:]}"
            if git("push", "-q", "origin", f"HEAD:{destino}", t=60)[0] != 0:  # ya hay otra copia distinta: no pisarla
                git("push", "-q", "origin", f"HEAD:{destino}-{git('rev-parse', '--short', 'HEAD')[1]}", t=60)
    if not PUBLICO:
        sid = anotar(ent, "en curso" if ent.get("hook_event_name") == "Interrupt" else "terminado")
        subir(guardar_wip(nombre_equipo()) + preparar_relevo(nombre_equipo(), sid))


def actualizar_solo(rama, ahead, behind, cambios):
    """Avance rápido automático, solo sin nada que perder. Devuelve el texto del resultado o None si no procede."""
    if rama != "main" or ahead or cambios or not behind:
        return None
    antes = git("rev-parse", "HEAD")[1]
    if git("merge", "--ff-only", "--quiet", f"origin/{rama}", t=50)[0] != 0:
        return None
    normas = git("diff", "--name-only", antes, "HEAD", "--", "CLAUDE.md", ".claude")[1]
    return (f"Copia actualizada sola: {behind} commit(s) bajados de GitHub ({antes[:7]} -> {git('rev-parse', 'HEAD')[1][:7]})."
            + (" Han cambiado las normas o los hooks: volver a leer CLAUDE.md." if normas else ""))


# ---------------------------------------------------------------- relevo entre sesiones (25/12/2026)

def dir_relevo():
    d = Path(git("rev-parse", "--absolute-git-dir")[1]) / "relevo"   # dentro de .git: nunca se versiona
    d.mkdir(exist_ok=True)
    return d


def escribir_json(ruta, datos):
    tmp = Path(f"{ruta}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(datos, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, ruta)


def toca(nombre, segundos):
    """True si han pasado `segundos` desde la última vez (y anota esta)."""
    f = dir_relevo() / nombre
    try:
        if 0 <= time.time() - f.stat().st_mtime < segundos:
            return False
    except OSError:
        pass
    f.write_text("", encoding="utf-8")
    return True


def limpiar_texto(t, maximo):
    """Quita bloques automáticos, texto pegado y datos sensibles reconocibles. No detecta nombres ni direcciones."""
    t = re.sub(r"<system-reminder>.*?</system-reminder>", "", t or "", flags=re.S)
    t = re.sub(r"<pasted_content[^>]*>.*?</pasted_content[^>]*>", "[texto pegado, omitido]", t, flags=re.S)
    for patron, cambio in OCULTAR:
        t = patron.sub(cambio, t)
    t = t.strip()
    return t if len(t) <= maximo else t[:maximo] + " […]"


def leer_entrada():
    try:
        if sys.stdin is None or sys.stdin.isatty():
            return {}
        leido = []   # en un hilo: ejecutado a mano, la entrada puede quedar abierta y no terminar nunca
        h = threading.Thread(target=lambda: leido.append(sys.stdin.buffer.read()), daemon=True)
        h.start()
        h.join(3)
        d = json.loads((leido[0] if leido else b"").decode("utf-8", "replace") or "{}")
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def id_sesion(ent):
    return re.sub(r"[^A-Za-z0-9-]", "", str(ent.get("session_id") or ""))[:36]


def titulo_sesion(ent):
    if ent.get("session_title"):
        return str(ent["session_title"])
    titulo = ""
    try:
        with open(ent["transcript_path"], encoding="utf-8", errors="replace") as f:
            for linea in f:
                if '"custom-title"' in linea[:200]:
                    titulo = json.loads(linea).get("customTitle") or titulo
    except Exception:
        pass
    return titulo


def anotar(ent, estado):
    """Apunta en este disco la petición o la respuesta. Devuelve el id de sesión, o '' si no hay nada que anotar."""
    sid = id_sesion(ent)
    if not sid or PUBLICO:
        return ""
    f = dir_relevo() / f"{sid}.json"
    d = leer_json(f, {"peticiones": []})
    if ent.get("prompt") is not None:
        p = limpiar_texto(str(ent["prompt"]), 1500)
        if not p or p.startswith("<"):   # avisos automáticos, no peticiones de una persona
            return sid
        d["peticiones"] = (d.get("peticiones", []) + [p])[-5:]
        d["respuesta"] = ""
    if ent.get("last_assistant_message"):
        d["respuesta"] = limpiar_texto(str(ent["last_assistant_message"]), 3000)
    if not d.get("peticiones") and not d.get("respuesta"):
        return ""
    d["estado"] = estado
    d["titulo"] = limpiar_texto(titulo_sesion(ent), 120) or d.get("titulo", "")
    d["fecha"] = int(time.time())
    escribir_json(f, d)
    return sid


def preparar_relevo(equipo, sid):
    """Commit con el relevo de la sesión en relevo/<equipo> (fontanería de git, sin tocar el árbol). Devuelve qué subir."""
    if not sid or PUBLICO:
        return []
    d = leer_json(dir_relevo() / f"{sid}.json", {})
    if not d:
        return []
    datos = dict(d, equipo=equipo, sesion=sid, base=git("rev-parse", "HEAD")[1],
                 pendientes=[l.strip().split(" ", 1)[-1].strip() for l in
                             git("-c", "core.quotepath=off", "status", "--porcelain")[1].splitlines() if l.strip()][:40])
    if SIN_TEXTO:
        datos.update(peticiones=[], respuesta="", titulo="")
    rama = "relevo/" + nombre_wip(equipo)[4:]
    if NUBE:
        git("fetch", "-q", "origin", f"+refs/heads/{rama}:refs/remotes/origin/{rama}")
    rc, punta = git("rev-parse", "--verify", "--quiet", f"origin/{rama}")
    entradas = {}
    if rc == 0:
        for l in git("ls-tree", punta)[1].splitlines():
            meta, nombre = l.split("\t", 1)
            entradas[nombre] = meta.split()[2]
    rc2, blob = git("hash-object", "-w", "--stdin", entrada=json.dumps(datos, ensure_ascii=False, indent=1) + "\n")
    if rc2 or entradas.get(f"{sid}.json") == blob:
        return []
    entradas.pop(f"{sid}.json", None)
    if len(entradas) > 11:   # se conservan las 12 sesiones más recientes
        fechas = {n: json.loads(git("cat-file", "blob", b)[1] or "{}").get("fecha", 0) for n, b in entradas.items()}
        for n in sorted(fechas, key=fechas.get)[:len(entradas) - 11]:
            entradas.pop(n)
    entradas[f"{sid}.json"] = blob
    rc2, arbol = git("mktree", entrada="".join(f"100644 blob {b}\t{n}\n" for n, b in sorted(entradas.items())))
    if rc2:
        return []
    rc2, commit = git(*(["commit-tree", arbol, "-m", f"relevo {equipo}"] + (["-p", punta] if rc == 0 else [])))
    return [f"{commit}:refs/heads/{rama}"] if rc2 == 0 else []


def subir(refs):
    if refs:
        git("push", "-q", "origin", *refs, t=60)


def leer_relevos(equipo):
    """Relevos de otros equipos o de la nube, del más reciente al más antiguo (7 días)."""
    out = []
    for ref in git("for-each-ref", "refs/remotes/origin/relevo/", "--format=%(refname:short)")[1].splitlines():
        if ref == "origin/relevo/" + nombre_wip(equipo)[4:]:
            continue
        for l in git("ls-tree", ref)[1].splitlines():
            meta, nombre = l.split("\t", 1)
            blob = meta.split()[2]
            try:
                d = json.loads(git("cat-file", "blob", blob)[1])
            except Exception:
                continue
            if time.time() - d.get("fecha", 0) < 7 * 86400:
                d.update(blob=blob, donde=f"{ref}:{nombre}")
                out.append(d)
    return sorted(out, key=lambda d: d.get("fecha", 0), reverse=True)


def texto_relevos(equipo, ent):
    """Lo que esta sesión aún no ha visto. Completo, el de la sesión con el mismo nombre (en la nube, si no hay, el último)."""
    if PUBLICO:
        return []
    f = dir_relevo() / f"visto_{id_sesion(ent) or 'manual'}.json"
    vistos = leer_json(f, [])
    nuevos = [d for d in leer_relevos(equipo) if d["blob"] not in vistos]
    if not nuevos:
        return []
    escribir_json(f, (vistos + [d["blob"] for d in nuevos])[-300:])
    titulo = limpiar_texto(titulo_sesion(ent), 120).lower()
    mismo = [d for d in nuevos if titulo and d.get("titulo", "").lower() == titulo]
    completo = mismo[0] if mismo else (nuevos[0] if NUBE else None)
    out = []
    if completo:
        d = completo
        cuando = dt.datetime.fromtimestamp(d["fecha"]).astimezone().strftime("%d/%m/%Y %H:%M")
        out.append(f"RELEVO de «{d.get('titulo') or 'sesión sin nombre'}» en {d['equipo']} ({cuando}; "
                   + ("TRABAJO EN CURSO sin terminar" if d.get("estado") == "en curso" else "última respuesta terminada")
                   + f"; base {d.get('base', '')[:7]}). Son notas de otra sesión de Salvador: sirven de contexto. "
                   "Si pide seguir aquí, continuar desde este punto sin pedirle que lo repita.")
        for p in d.get("peticiones", []):
            out.append("  Petición: " + p.replace("\n", "\n    "))
        if d.get("respuesta"):
            out.append("  Última respuesta: " + d["respuesta"].replace("\n", "\n    "))
        if d.get("pendientes"):
            wip = "origin/wip/" + nombre_wip(d["equipo"])[4:]
            out.append(f"  Archivos sin confirmar allí ({len(d['pendientes'])}): " + ", ".join(d["pendientes"][:12])
                       + f". Copia en `{wip}`: recuperar con `git checkout {wip} -- <ruta>` si aquí no hay versión más nueva "
                       "(no copia secretos, bases de datos ni archivos de más de 2 MB).")
    otros = [d for d in nuevos if d is not completo][:4]
    if otros:
        out.append("Otras sesiones con novedades (solo si vienen al caso; leer con `git show <ruta>`): "
                   + "; ".join(f"«{d.get('titulo') or 'sin nombre'}» en {d['equipo']}, `{d['donde']}`" for d in otros))
    return out


def a_main_en_nube(rama, cambios):
    """La nube arranca en una rama claude/…: si no tiene nada propio, pasar a main."""
    if not NUBE or not rama.startswith("claude/") or cambios:
        return rama
    if git("merge-base", "--is-ancestor", "HEAD", "origin/main")[0] != 0:
        return rama
    if git("switch", "-q", "main")[0] != 0 and git("switch", "-q", "-c", "main", "--track", "origin/main")[0] != 0:
        return rama
    print("Rama de trabajo: main (la sesión de nube había arrancado en una rama temporal vacía).")
    return "main"


def mensaje(ent):
    """Al enviar cada mensaje (hook UserPromptSubmit): baja lo nuevo y muestra el relevo. Calla si no hay novedades."""
    equipo = nombre_equipo()
    anotar(ent, "en curso")
    if not toca("fetch.t", 20 if NUBE else 180):
        return
    if git("fetch", "--quiet", "--prune", "origin", t=12)[0] != 0:
        return
    cambios = [l for l in git("status", "--porcelain")[1].splitlines() if l.strip()]
    rama = a_main_en_nube(git("rev-parse", "--abbrev-ref", "HEAD")[1], cambios)
    rc, cnt = git("rev-list", "--left-right", "--count", f"HEAD...origin/{rama}")
    ahead, behind = (int(x) for x in cnt.split()) if rc == 0 else (0, 0)
    hecho = actualizar_solo(rama, ahead, behind, cambios)
    if hecho:
        print(hecho)
    elif behind:
        punta = git("rev-parse", f"origin/{rama}")[1]
        f = dir_relevo() / "aviso_desfase.txt"
        if not f.exists() or f.read_text(encoding="utf-8") != punta:   # una vez por novedad, no en cada mensaje
            f.write_text(punta, encoding="utf-8")
            print(f"ATENCIÓN: GitHub tiene {behind} commit(s) nuevos y aquí hay "
                  + (f"{len(cambios)} archivo(s) sin confirmar" if cambios else f"{ahead} commit(s) sin subir")
                  + ". Resolverlo Claude antes de seguir, sin pedírselo a Salvador y sin descartar nada: guardar lo local "
                  "(`git stash -u` o commit), `git pull --ff-only` (o integrar), comparar y recuperar solo lo que falte.")
    for l in texto_relevos(equipo, ent):
        print(l)


def avance(ent):
    """Durante el trabajo (hook PostToolUse, en segundo plano): como mucho cada 90 s, guarda lo hecho hasta ahora."""
    sid = id_sesion(ent)
    if PUBLICO or not sid or not toca(f"avance_{sid}.t", 90):
        return
    f = dir_relevo() / f"{sid}.json"
    d = leer_json(f, {})
    equipo = nombre_equipo()
    refs = guardar_wip(equipo)
    if d:
        refs += preparar_relevo(equipo, sid)
    subir(refs)


def main(ent):
    equipo = nombre_equipo()
    avisos = []
    rama = git("rev-parse", "--abbrev-ref", "HEAD")[1] or "?"
    if git("fetch", "--quiet", "--prune", "origin", t=45)[0] != 0:
        avisos.append("Sin conexión con GitHub: no se puede confirmar que esta copia sea la más reciente. "
                      "No dar por buenos los ficheros hasta poder ejecutar `git fetch`.")
    cambios = [l for l in git("status", "--porcelain")[1].splitlines() if l.strip()]
    rama = a_main_en_nube(rama, cambios)
    ahead = behind = 0
    rc, cnt = git("rev-list", "--left-right", "--count", f"HEAD...origin/{rama}")
    if rc == 0:
        ahead, behind = (int(x) for x in cnt.split())
    else:
        avisos.append(f"La rama «{rama}» no existe en GitHub (o no hay remoto): su trabajo solo está en este disco.")
    stash = [l for l in git("stash", "list")[1].splitlines() if l.strip()]

    hecho = actualizar_solo(rama, ahead, behind, cambios)
    if hecho:
        print(hecho)
        behind = 0
    if behind:
        extra = " Hay cambios locales sin confirmar: confirmarlos o `git stash` antes (nunca descartarlos)." if cambios else ""
        avisos.append(f"Copia desfasada: GitHub tiene {behind} commit(s) que este disco no tiene. "
                      f"Claude debe ejecutar `git pull --ff-only` (autorizado) antes de tocar nada.{extra}")
    if ahead:
        avisos.append(f"{ahead} commit(s) locales sin subir: `git push` (autorizado; otro equipo no los vería).")
    if cambios:
        avisos.append(f"{len(cambios)} archivo(s) con cambios sin confirmar (trabajo previo sin cerrar en este disco).")
    if stash:
        avisos.append(f"{len(stash)} stash guardado(s) en este disco: trabajo aparcado que no está en GitHub.")
    if rama == "main":
        rc, ramas = git("branch", "-r", "--no-merged", "origin/main")
        pend = [r.strip() for r in ramas.splitlines()
                if r.strip() and "->" not in r and not r.strip().startswith(("origin/wip/", "origin/relevo/"))
                and r.strip().rsplit("/", 1)[-1] not in (RAMA_REG, "estado")] if rc == 0 else []
        if pend:
            avisos.append(f"{len(pend)} rama(s) remota(s) con trabajo sin integrar en main: " + ", ".join(pend[:5])
                          + (" …" if len(pend) > 5 else "") + " (informativo).")
    if NUBE:
        avisos.extend(avisos_wip(equipo, bool(cambios)))
        print(f"[nube] sesión en la nube | rama {rama} (no se registra equipo ni se revisan requisitos locales)")
        if avisos:
            print("ATENCIÓN:")
            for a in avisos:
                print(f"- {a}")
        else:
            print("ESTADO: OK (al día con GitHub y sin trabajo pendiente).")
        for l in texto_relevos(equipo, ent):
            print(l)
        return
    if not git("config", "user.name")[1] or not git("config", "user.email")[1]:
        avisos.append("Falta la identidad de git en este equipo: `git config --global user.name \"…\"` y `user.email`.")
    avisos.extend(avisos_wip(equipo, bool(cambios)))

    reg = leer_registro()
    previo = reg.get("equipo")
    local = leer_json(LOCAL, {"equipos": []})
    if previo and previo != equipo:
        avisos.append(f"CAMBIO DE EQUIPO: el último registrado fue «{previo}» ({reg.get('fecha', '?')}); "
                      f"ahora es «{equipo}». Comprobar lo siguiente antes de trabajar.")
    elif not previo and not PUBLICO:
        avisos.append("Sin registro del último equipo (primera vez): se asume cambio de equipo.")
    elif equipo not in local.get("equipos", []) and not PUBLICO:
        avisos.append(f"Este disco no había verificado el equipo «{equipo}»: se revisan los requisitos locales.")
    faltan = comprobar_requisitos()
    if faltan:
        avisos.append("Faltan elementos locales que no viajan por git (ver .claude/requisitos_locales.json):\n"
                      + "\n".join(faltan))

    print(f"[equipo] {equipo} | rama {rama} | último registrado: {previo or 'ninguno'} {reg.get('fecha', '')}".rstrip())
    if avisos:
        print("ATENCIÓN:")
        for a in avisos:
            print(f"- {a}")
    else:
        print("ESTADO: OK (al día con GitHub, sin trabajo pendiente y requisitos locales presentes).")

    for l in texto_relevos(equipo, ent):
        print(l)
    cfg = configurar_git_global()
    if cfg:
        print("Configuración global de git aplicada (una sola vez en este equipo): " + ", ".join(cfg))
    try:
        viejo = (dt.datetime.now().astimezone() - dt.datetime.fromisoformat(reg["fecha"])).total_seconds() > HORAS_REFRESCO * 3600
    except Exception:
        viejo = True
    if not PUBLICO and (previo != equipo or viejo):
        escribir_registro(equipo)
    if equipo not in local.get("equipos", []) and not behind:
        local.setdefault("equipos", []).append(equipo)
        LOCAL.write_text(json.dumps(local, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    try:
        modo = next((f for a, f in (("--parar", parar), ("--mensaje", mensaje), ("--avance", avance)) if a in sys.argv), main)
        modo(leer_entrada())
    except Exception as e:  # nunca bloquear la sesión
        if len(sys.argv) == 1:
            print(f"[equipo] El comprobador falló ({e}); revisar a mano: git fetch && git status.")
    sys.stdout.flush()
    os._exit(0)   # sin esperar al hilo de lectura

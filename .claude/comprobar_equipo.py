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
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
LOCAL = RAIZ / ".claude" / "equipo_local.json"      # ignorado por git: equipos ya verificados en este disco
REQ = RAIZ / ".claude" / "requisitos_locales.json"
RAMA_REG = "estado-equipo"
HORAS_REFRESCO = 3
NUBE = os.environ.get("CLAUDE_CODE_REMOTE", "").strip().lower() == "true"
PUBLICO = (RAIZ / ".claude" / "repositorio_publico").exists()
MAX_WIP = 2_000_000   # bytes: los archivos nuevos mayores no entran en la instantánea
EXCLUIR_WIP = re.compile(r"(^|/)((reports|informes|data)/.*|.*\.local(\.|$).*|\.env.*|.*\.(key|pem|pfx|p12|db|sqlite3?|qgz|qgs~|gpkg|zip|rar|7z)|.*(token|secret|credencial|password).*)$", re.I)
CONFIG_GLOBAL = {"pull.ff": "only", "fetch.prune": "true", "rebase.autoStash": "true"}


def git(*args, t=25, entrada=None, glob_cfg=False, env_extra=None):
    cmd = ["git"] + ([] if glob_cfg else ["-C", str(RAIZ)]) + list(args)
    env = dict(os.environ, GIT_AUTHOR_NAME="comprobar_equipo", GIT_AUTHOR_EMAIL="noreply@anthropic.com",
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
    commit «limpio» para que otros equipos dejen de avisar."""
    rc, head = git("rev-parse", "--verify", "--quiet", "HEAD")
    if rc:
        return
    rama = nombre_wip(equipo)
    rc, gd = git("rev-parse", "--absolute-git-dir")
    if rc:
        return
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
        return
    arbol, sucio = arbol_head, False
    if incluir:
        idx = os.path.join(gd, "wip_index_tmp")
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
            return   # nada nuevo que guardar
    elif not sucio:
        return       # nunca hubo instantánea y no hay nada que guardar
    msg = f"{'wip' if sucio else 'limpio'} {equipo} base {head}"
    args = ["commit-tree", arbol, "-m", msg] + (["-p", punta] if rc == 0 else [])
    rc, commit = git(*args)
    if rc == 0:
        git("push", "-q", "origin", f"{commit}:refs/heads/{rama}", t=60)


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


def parar():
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
        guardar_wip(nombre_equipo())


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


def main():
    equipo = nombre_equipo()
    avisos = []
    rama = git("rev-parse", "--abbrev-ref", "HEAD")[1] or "?"
    if git("fetch", "--quiet", "origin", t=45)[0] != 0:
        avisos.append("Sin conexión con GitHub: no se puede confirmar que esta copia sea la más reciente. "
                      "No dar por buenos los ficheros hasta poder ejecutar `git fetch`.")
    ahead = behind = 0
    rc, cnt = git("rev-list", "--left-right", "--count", f"HEAD...origin/{rama}")
    if rc == 0:
        ahead, behind = (int(x) for x in cnt.split())
    else:
        avisos.append(f"La rama «{rama}» no existe en GitHub (o no hay remoto): su trabajo solo está en este disco.")
    cambios = [l for l in git("status", "--porcelain")[1].splitlines() if l.strip()]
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
                if r.strip() and "->" not in r and not r.strip().startswith("origin/wip/")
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
        parar() if "--parar" in sys.argv else main()
    except Exception as e:  # nunca bloquear la sesión
        if "--parar" not in sys.argv:
            print(f"[equipo] El comprobador falló ({e}); revisar a mano: git fetch && git status.")
    sys.exit(0)

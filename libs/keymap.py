"""Parse a ZMK .keymap into the JSON model the web page renders.

Ported unchanged from zmk-charybdis/tools/visualizer/server.py.
"""
import logging
import os
import re


def _strip_comments(src):
    src = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
    return re.sub(r"//[^\n]*", "", src)


def _bindings(body):
    """'&kp A  &hml LALT R' -> [['kp','A'], ['hml','LALT','R']]"""
    return [part.split() for part in body.split("&")[1:] if part.strip()]


def _block(src, start):
    """Return the text inside the braces that open at or after index `start`."""
    i = src.index("{", start)
    depth = 0
    for j in range(i, len(src)):
        if src[j] == "{":
            depth += 1
        elif src[j] == "}":
            depth -= 1
            if depth == 0:
                return src[i + 1 : j]
    raise ValueError("unbalanced braces")


def parse_auto_mouse(config_dir):
    """Read the trackball's auto-mouse settings (zmk,input-processor-temp-layer) from the shield overlay."""
    am = {"layer": None, "timeout": 700, "idle": 0, "excluded": []}
    for root, _, files in os.walk(config_dir):
        for f in files:
            if not f.endswith((".overlay", ".dtsi")):
                continue
            src = _strip_comments(open(os.path.join(root, f), encoding="utf-8").read())
            for m in re.finditer(r"(\w+)\s*:\s*[\w-]+\s*\{", src):
                body = _block(src, m.end() - 1)
                if '"zmk,input-processor-temp-layer"' not in body:
                    continue
                idle = re.search(r"require-prior-idle-ms\s*=\s*<(\d+)>", body)
                ex = re.search(r"excluded-positions\s*=\s*<([^>]*)>", body)
                use = re.search(r"&" + m.group(1) + r"\s+(\d+)\s+(\d+)\s*>", src)
                am["idle"] = int(idle.group(1)) if idle else 0
                am["excluded"] = [int(x) for x in ex.group(1).split()] if ex else []
                if use:
                    am["layer"], am["timeout"] = int(use.group(1)), int(use.group(2))
                return am
    return am


def parse_keymap(path):
    src = _strip_comments(open(path, encoding="utf-8").read())
    defines = {k: int(v) for k, v in re.findall(r"^\s*#define\s+(\w+)\s+(\d+)\s*$", src, flags=re.M)}

    # hold-tap behaviours: name -> {hold: behaviour, tap: behaviour}
    hold_taps = {"mt": {"hold": "kp", "tap": "kp"}, "lt": {"hold": "mo", "tap": "kp"}}
    for m in re.finditer(r"(\w+)\s*:\s*[\w-]+\s*\{", src):
        body = _block(src, m.end() - 1)
        if '"zmk,behavior-hold-tap"' in body:
            b = re.search(r"bindings\s*=\s*<&(\w+)>\s*,\s*<&(\w+)>", body)
            if b:
                hold_taps[m.group(1)] = {"hold": b.group(1), "tap": b.group(2)}
    macros = [m.group(1) for m in re.finditer(r"(\w+)\s*:\s*[\w-]+\s*\{", src)
              if '"zmk,behavior-macro' in _block(src, m.end() - 1)]
    # display-name on a behaviour (ZMK Studio's label) is drawn instead of its node name
    names = {}
    for m in re.finditer(r"(\w+)\s*:\s*[\w-]+\s*\{", src):
        body = _block(src, m.end() - 1)
        dn = re.search(r'display-name\s*=\s*"([^"]*)"', body)
        if dn and '"zmk,behavior-' in body:
            names[m.group(1)] = dn.group(1)
    # tap-dance behaviours: name -> [binding for 1 tap, 2 taps, ...]
    tap_dances = {}
    for m in re.finditer(r"(\w+)\s*:\s*[\w-]+\s*\{", src):
        body = _block(src, m.end() - 1)
        if '"zmk,behavior-tap-dance"' in body:
            b = re.search(r"bindings\s*=\s*([^;]*);", body)
            if b:
                tap_dances[m.group(1)] = [_bindings(x)[0] for x in re.findall(r"<([^>]*)>", b.group(1))]

    # mod-morphs (one binding, another with a modifier held) and adaptive keys (a binding
    # that changes after certain keys): name -> {"normal": binding, "shifted": binding}
    morphs = {}
    for m in re.finditer(r"(\w+)\s*:\s*[\w-]+\s*\{", src):
        body = _block(src, m.end() - 1)
        b = re.search(r"bindings\s*=\s*([^;]*);", body)
        if not b:
            continue
        parts = [_bindings(x) for x in re.findall(r"<([^>]*)>", b.group(1))]
        if '"zmk,behavior-mod-morph"' in body and len(parts) >= 2 and parts[0] and parts[1]:
            morphs[m.group(1)] = {"normal": parts[0][0], "shifted": parts[1][0]}
        elif '"zmk,behavior-adaptive-key"' in body and parts and parts[0]:
            morphs[m.group(1)] = {"normal": parts[0][0], "shifted": None}

    km_at = src.index('"zmk,keymap"')
    km = src[km_at:]
    layers = []
    for m in re.finditer(r"(\w+)\s*\{\s*(?:display-name\s*=\s*\"([^\"]*)\"\s*;)?\s*bindings\s*=\s*<(.*?)>\s*;", km, re.S):
        layers.append({"id": m.group(1), "name": m.group(2) or m.group(1), "bindings": _bindings(m.group(3))})

    combos = []
    cm = re.search(r"combos\s*\{", src)
    if cm:
        for m in re.finditer(r"(\w+)\s*\{([^{}]*)\}", _block(src, cm.end() - 1)):
            body = m.group(2)
            kp = re.search(r"key-positions\s*=\s*<([^>]*)>", body)
            b = re.search(r"bindings\s*=\s*<([^>]*)>", body)
            ly = re.search(r"layers\s*=\s*<([^>]*)>", body)
            if kp and b:
                lay = [defines.get(t, t) for t in ly.group(1).split()] if ly else []
                combos.append({
                    "id": m.group(1),
                    "positions": [int(x) for x in kp.group(1).split()],
                    "binding": _bindings(b.group(1))[0],
                    "layers": [int(x) for x in lay if str(x).isdigit()],
                })

    return {
        "autoMouse": parse_auto_mouse(os.path.dirname(path)),
        "file": os.path.relpath(path),
        "mtime": os.path.getmtime(path),
        "defines": defines,
        "holdTaps": hold_taps,
        "macros": macros,
        "names": names,
        "tapDances": tap_dances,
        "morphs": morphs,
        "layers": layers,
        "combos": combos,
    }


# --------------------------------------------------------------------------- git ref

CACHE_DIR = os.path.join(os.path.expanduser("~"), ".cache", "keyboard-companion", "keymaps")


_TOPLEVEL = {}  # keymap folder -> repo root (doesn't change while the app runs)
_LAST_GOOD = {}  # (path, ref) -> last result, shown if git fails to start
GIT_START_FAILED = 0xC0000000  # Windows NTSTATUS exit codes: git crashed before it ran


def _git(repo, *args):
    import subprocess
    import time

    kw = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    for attempt in range(3):
        r = subprocess.run(["git", "-C", repo, *args], capture_output=True, stdin=subprocess.DEVNULL, **kw)
        if r.returncode == 0:
            return r.stdout
        # On Windows git.exe sometimes fails to start (0xC0000142, DLL init failed) when it's
        # spawned often from an app with no console. That's not a git error: try again.
        if r.returncode < GIT_START_FAILED:
            break
        time.sleep(0.2 * (attempt + 1))
    err = r.stderr.decode(errors="replace").strip()
    code = f"0x{r.returncode:08X}" if r.returncode >= GIT_START_FAILED else r.returncode
    raise RuntimeError(f"git {' '.join(args)} failed ({code}){': ' + err if err else ''}")


def keymap_at_ref(path, ref):
    """Return (local path, label) for the keymap as committed on a git ref.

    The keymap's folder (overlays included, for the auto-mouse settings) is
    extracted once per commit into ~/.cache, so the page shows what's on a branch
    (e.g. the one that's flashed) whatever is checked out in the working tree.
    """
    import io
    import tarfile

    folder = os.path.dirname(os.path.abspath(path))
    try:
        if folder not in _TOPLEVEL:
            _TOPLEVEL[folder] = _git(folder, "rev-parse", "--show-toplevel").decode().strip()
        repo = _TOPLEVEL[folder]
        sha = _git(repo, "rev-parse", "--verify", ref + "^{commit}").decode().strip()
    except RuntimeError as e:
        # Keep showing the last keymap rather than an error if git hiccups
        if (path, ref) in _LAST_GOOD:
            logging.warning(f"{e}; showing the last keymap read from {ref}")
            return _LAST_GOOD[(path, ref)]
        raise
    rel = os.path.relpath(os.path.abspath(path), repo)
    dest = os.path.join(CACHE_DIR, sha)
    if not os.path.isdir(dest):
        data = _git(repo, "archive", "--format=tar", sha, "--", os.path.dirname(rel))
        tmp = dest + ".tmp"
        with tarfile.open(fileobj=io.BytesIO(data)) as tar:
            tar.extractall(tmp, filter="data")
        os.replace(tmp, dest)
    result = os.path.join(dest, rel), f"{ref} ({sha[:7]}):{rel}"
    _LAST_GOOD[(path, ref)] = result
    return result

"""
Run Path of Building (PoE2) headless with the MCP bridge: no window, no focus dependence.

Why: the bridge addon answers from inside PoB's OnFrame, and the GUI host
(SimpleGraphic.dll) only runs frames while its window gets messages. With
another app focused (the game) it stalls completely, and the frame pump's
posted WM_MOUSEMOVE does not wake it. Headless mode runs PoB's own Lua calc
code in PoB's own LuaJIT (lua51.dll from the install) with no window at all,
looping OnFrame every 10 ms, so the bridge always answers.

Data flow:
  start_headless(port)
    -> ensure_working_copy(): installed PoB -> private copy of its Lua tree in
       cache/pob_headless/tree (re-copied only when the install changes) +
       overlay (repo add-on with an env-driven port, Launch.lua loader hook,
       pob_addon/headless/HeadlessBridge.lua, _SimpleGraphic.def.lua)
    -> subprocess `python -m src.pob.headless --port N`
       -> run_in_process(): ctypes on lua51.dll, chdir into the copy,
          run HeadlessBridge.lua (blocks forever)
    -> poll PoBClient(port).ping() until the bridge answers -> return port

The user's installed PoB is only read, never modified. The GUI add-on keeps
its fixed port 49085: only the copy's config.lua reads POB_BRIDGE_PORT.

_SimpleGraphic.def.lua (upstream PoB's SimpleGraphic API stubs, MIT) is not
vendored. Packaged PoB releases do not ship it, so it is looked up in the
install, then POB_SIMPLEGRAPHIC_DEF, then PoB source checkouts.

Windows-only in practice (the packaged PoB ships Windows DLLs).
"""

from __future__ import annotations

import argparse
import atexit
import hashlib
import json
import logging
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

try:
    from . import installer
except ImportError:  # pragma: no cover - direct execution fallback
    from src.pob import installer  # type: ignore

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CACHE_DIR = REPO_ROOT / "cache" / "pob_headless"
DEFAULT_HEADLESS_PORT = 49100  # clear of the GUI add-on's 49085-49088
GUI_BRIDGE_PORTS = range(49085, 49089)

# Folders and files of PoB's Lua tree the headless copy needs. manifest.xml is
# left out on purpose: without it PoB runs in dev mode, which keeps its
# settings (userPath) inside the copy instead of the user's real PoB folder.
COPY_DIRS = ("Classes", "Modules", "Data", "TreeData", "lua")
COPY_FILES = ("Launch.lua", "GameVersions.lua", "UpdateCheck.lua")
RUNTIME_DLLS = ("lua51.dll", "socket.dll", "zlib1.dll")
SIMPLEGRAPHIC_DEF = "_SimpleGraphic.def.lua"
BRIDGE_LUA = "HeadlessBridge.lua"
STAMP_NAME = ".mcp_headless_stamp.json"
COPY_LAYOUT_VERSION = 1  # bump when COPY_DIRS/COPY_FILES change

# The copy's config.lua reads its port from the environment instead.
_PORT_LINE = re.compile(r"^MCPConfig\.PORT\s*=.*$", re.MULTILINE)
ENV_PORT_LINE = (
    'MCPConfig.PORT = tonumber(os.getenv("POB_BRIDGE_PORT") or "") or 49085'
    "  -- headless copy: port from env"
)


class HeadlessError(RuntimeError):
    """Headless PoB could not be prepared or started; the message says why."""


@dataclass
class PoBRuntime:
    """Where an installed PoB keeps its Lua tree and its native runtime."""

    install: Path
    tree_dir: Path  # Launch.lua, Classes/, Modules/, Data/, TreeData/
    runtime_dir: Path  # lua51.dll, socket.dll, zlib1.dll, lua/


@dataclass
class WorkingCopy:
    """A prepared headless working copy and the runtime it runs on."""

    path: Path
    runtime: PoBRuntime
    refreshed: bool  # True if the Lua tree was (re-)copied this call


# ---------------------------------------------------------------------------
# Locating the install
# ---------------------------------------------------------------------------


def resolve_runtime(pob_path: Optional[Path] = None) -> PoBRuntime:
    """Find the installed PoB and the folders headless mode needs from it.

    Root layout (packaged release): everything sits in the install root.
    Src layout (source checkout): the Lua tree is in src/, the DLLs and lua/
    in runtime/ (if the checkout has one).
    """
    if pob_path is None:
        pob_path = installer.find_pob_installation()
    if pob_path is None:
        raise HeadlessError(
            "Path of Building (PoE2) is not installed (or not found). Install it, "
            "or set POB_PATH to its folder."
        )
    pob_path = Path(pob_path)
    layout = installer._pob_layout(pob_path)
    if layout is None:
        raise HeadlessError(f"Not a PoB install (no Launch.lua): {pob_path}")

    if layout == "root":
        tree_dir = runtime_dir = pob_path
    else:
        tree_dir = pob_path / "src"
        runtime_dir = pob_path / "runtime" if (pob_path / "runtime").is_dir() else pob_path

    missing = [d for d in RUNTIME_DLLS if not (runtime_dir / d).is_file()]
    if not (runtime_dir / "lua").is_dir():
        missing.append("lua/")
    if missing:
        raise HeadlessError(
            f"PoB at {pob_path} lacks the runtime headless mode needs "
            f"({', '.join(missing)} in {runtime_dir}). Use the packaged Windows release."
        )
    return PoBRuntime(install=pob_path, tree_dir=tree_dir, runtime_dir=runtime_dir)


def _source_checkout_roots() -> List[Path]:
    """PoB source checkouts that may hold _SimpleGraphic.def.lua."""
    home = Path.home()
    roots = [
        home / "ClaudesPathOfExile2EnhancementService" / "pob2-oracle-1.0",
        home / "ClaudesPathOfExile2EnhancementService" / "PathOfBuilding-PoE2",
    ]
    roots.extend(installer._candidate_install_paths())
    return roots


def find_simplegraphic_def(runtime: PoBRuntime) -> Path:
    """Locate upstream PoB's _SimpleGraphic.def.lua (headless API stubs).

    Order: the install's Lua tree, POB_SIMPLEGRAPHIC_DEF, then PoB source
    checkouts (``<root>/src/_SimpleGraphic.def.lua``).
    """
    candidates = [runtime.tree_dir / SIMPLEGRAPHIC_DEF, runtime.install / "src" / SIMPLEGRAPHIC_DEF]
    env = os.environ.get("POB_SIMPLEGRAPHIC_DEF")
    if env:
        candidates.append(Path(env))
    candidates.extend(root / "src" / SIMPLEGRAPHIC_DEF for root in _source_checkout_roots())
    for c in candidates:
        if c.is_file():
            return c
    raise HeadlessError(
        f"{SIMPLEGRAPHIC_DEF} not found. Packaged PoB releases do not ship it: clone "
        "PathOfBuilding-PoE2 and set POB_SIMPLEGRAPHIC_DEF to its src/_SimpleGraphic.def.lua."
    )


def _bridge_lua_source() -> Path:
    """pob_addon/headless/HeadlessBridge.lua (source checkout or .mcpb bundle)."""
    here = Path(__file__).resolve()
    for c in (
        here.parents[2] / "pob_addon" / "headless" / BRIDGE_LUA,
        here.parents[1] / "pob_addon" / "headless" / BRIDGE_LUA,
    ):
        if c.is_file():
            return c
    raise HeadlessError(f"{BRIDGE_LUA} not found (expected pob_addon/headless/).")


# ---------------------------------------------------------------------------
# Working copy
# ---------------------------------------------------------------------------


def _file_sig(path: Path) -> str:
    try:
        st = path.stat()
        return f"{st.st_size}:{st.st_mtime_ns}"
    except OSError:
        return "missing"


def install_fingerprint(runtime: PoBRuntime) -> str:
    """Changes whenever the installed PoB changes (update, reinstall, other path).

    PoB's updater rewrites manifest.xml (it lists every file's hash), so its
    contents are the main signal; Launch.lua/GameVersions.lua stats cover
    source checkouts and hand edits.
    """
    h = hashlib.sha256(f"v{COPY_LAYOUT_VERSION}|{runtime.tree_dir.resolve()}".encode())
    for manifest in (runtime.tree_dir / "manifest.xml", runtime.tree_dir.parent / "manifest.xml"):
        if manifest.is_file():
            h.update(manifest.read_bytes())
            break
    for name in ("Launch.lua", "GameVersions.lua"):
        h.update(f"|{name}:{_file_sig(runtime.tree_dir / name)}".encode())
    return h.hexdigest()


def overlay_fingerprint(files: List[Path]) -> str:
    """Hash of the files laid over the copy (add-on, bridge, stubs)."""
    h = hashlib.sha256()
    for f in files:
        h.update(f.name.encode())
        h.update(f.read_bytes())
    return h.hexdigest()


def patch_config_port(text: str) -> str:
    """Make a config.lua take its port from POB_BRIDGE_PORT (copy only)."""
    new, count = _PORT_LINE.subn(ENV_PORT_LINE, text, count=1)
    if count != 1:
        raise HeadlessError("Add-on config.lua has no 'MCPConfig.PORT = ...' line to patch.")
    return new


def _read_stamp(copy_dir: Path) -> Dict[str, str]:
    try:
        return json.loads((copy_dir / STAMP_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _copy_tree(runtime: PoBRuntime, dest: Path) -> None:
    """Copy the PoB Lua tree (heavy: ~450 MB, mostly TreeData) into ``dest``."""
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    for name in COPY_DIRS:
        src = (runtime.runtime_dir if name == "lua" else runtime.tree_dir) / name
        if not src.is_dir():
            raise HeadlessError(f"PoB install is missing {src}")
        shutil.copytree(src, dest / name)
    for name in COPY_FILES:
        src = runtime.tree_dir / name
        if not src.is_file():
            raise HeadlessError(f"PoB install is missing {src}")
        shutil.copy2(src, dest / name)


def _apply_overlay(copy_dir: Path, addon_src: Path, bridge_lua: Path, sg_def: Path) -> None:
    """Lay the add-on, the loader hook and the headless entry point over the copy."""
    addons = copy_dir / "Addons" / "MCPBridge"
    addons.mkdir(parents=True, exist_ok=True)
    shutil.copy2(addon_src / "init.lua", copy_dir / "Addons" / "init.lua")
    for name in ("bridge.lua", "commands.lua"):
        shutil.copy2(addon_src / "MCPBridge" / name, addons / name)
    config = (addon_src / "MCPBridge" / "config.lua").read_text(encoding="utf-8")
    (addons / "config.lua").write_text(patch_config_port(config), encoding="utf-8")

    # The copy's Launch.lua must load Addons/init.lua even if the user never
    # installed the GUI add-on (or a PoB update removed the hook).
    if installer._patch_launch_lua(copy_dir / "Launch.lua") == "anchor_not_found":
        raise HeadlessError("Could not find where to hook the add-on loader in Launch.lua.")

    shutil.copy2(bridge_lua, copy_dir / BRIDGE_LUA)
    shutil.copy2(sg_def, copy_dir / SIMPLEGRAPHIC_DEF)
    (copy_dir / "user").mkdir(exist_ok=True)


def ensure_working_copy(
    pob_path: Optional[Path] = None, cache_dir: Optional[Path] = None
) -> WorkingCopy:
    """Build or refresh the private headless copy of PoB's Lua tree.

    The heavy Lua tree is re-copied only when ``install_fingerprint`` changes;
    the overlay (add-on, bridge, stubs) only when its own files change. Never
    writes to the installed PoB.
    """
    runtime = resolve_runtime(pob_path)
    sg_def = find_simplegraphic_def(runtime)
    addon_src = installer._bundled_addon_source()
    if addon_src is None:
        raise HeadlessError("Add-on source not found (expected pob_addon/src/Addons).")
    bridge_lua = _bridge_lua_source()

    cache_dir = Path(
        cache_dir or os.environ.get("POE2_MCP_POB_HEADLESS_CACHE") or DEFAULT_CACHE_DIR
    )
    copy_dir = cache_dir / "tree"
    install_fp = install_fingerprint(runtime)
    overlay_files = [
        addon_src / "init.lua",
        *(addon_src / "MCPBridge" / n for n in ("bridge.lua", "commands.lua", "config.lua")),
        bridge_lua,
        sg_def,
    ]
    overlay_fp = overlay_fingerprint(overlay_files)
    stamp = _read_stamp(copy_dir)

    refreshed = False
    if stamp.get("install") != install_fp or not copy_dir.is_dir():
        logger.info("Copying PoB Lua tree for headless mode into %s", copy_dir)
        staging = cache_dir / "tree.tmp"
        _copy_tree(runtime, staging)
        if copy_dir.exists():
            try:
                shutil.rmtree(copy_dir)
            except OSError as e:
                raise HeadlessError(
                    f"Could not replace the old headless copy {copy_dir} (a headless PoB "
                    f"may still be running from it; stop it first): {e}"
                ) from e
        staging.rename(copy_dir)
        refreshed = True
        stamp = {}

    if refreshed or stamp.get("overlay") != overlay_fp:
        _apply_overlay(copy_dir, addon_src, bridge_lua, sg_def)
        stamp = {"install": install_fp, "overlay": overlay_fp, "pob_path": str(runtime.install)}
        (copy_dir / STAMP_NAME).write_text(json.dumps(stamp, indent=2), encoding="utf-8")

    return WorkingCopy(path=copy_dir, runtime=runtime, refreshed=refreshed)


# ---------------------------------------------------------------------------
# Running (in this process)
# ---------------------------------------------------------------------------


def validate_port(port: int) -> int:
    """A usable headless port: 1024-65535 and not one the GUI add-on uses."""
    port = int(port)
    if not 1024 <= port <= 65535:
        raise HeadlessError(f"Port {port} is out of range (1024-65535).")
    if port in GUI_BRIDGE_PORTS:
        raise HeadlessError(
            f"Port {port} belongs to the GUI add-on (49085-49088); pick another for headless."
        )
    return port


def port_from_env(default: int = DEFAULT_HEADLESS_PORT) -> int:
    """POB_BRIDGE_PORT if set and numeric, else ``default``."""
    raw = os.environ.get("POB_BRIDGE_PORT", "").strip()
    return int(raw) if raw.isdigit() else default


def build_env(port: int, copy_dir: Path, runtime_dir: Path, base: Optional[dict] = None) -> dict:
    """Environment HeadlessBridge.lua and the copy's config.lua read."""
    env = dict(os.environ if base is None else base)
    env["POB_BRIDGE_PORT"] = str(port)
    env["POB_HEADLESS_DIR"] = copy_dir.as_posix()
    env["POB_HEADLESS_USER"] = (copy_dir / "user").as_posix()
    env["POB_ZLIB"] = (runtime_dir / "zlib1.dll").as_posix()
    env["PATH"] = f"{runtime_dir}{os.pathsep}{env.get('PATH', '')}"
    return env


def build_boot_chunk(runtime_dir: Path) -> str:
    """Lua that points package paths at the install's runtime, then runs the bridge."""
    rt = runtime_dir.as_posix().replace("\\", "/").replace('"', '\\"')
    return (
        f'package.path = "{rt}/lua/?.lua;{rt}/lua/?/init.lua;" .. package.path\n'
        f'package.cpath = "{rt}/?.dll;" .. package.cpath\n'
        f'dofile("{BRIDGE_LUA}")\n'
    )


def _exit_when_parent_dies(parent_pid: int) -> None:
    """Daemon thread: exit this process when ``parent_pid`` ends (no orphans)."""

    def watch() -> None:
        if sys.platform == "win32":
            import ctypes

            kernel32 = ctypes.windll.kernel32
            SYNCHRONIZE = 0x00100000
            handle = kernel32.OpenProcess(SYNCHRONIZE, False, parent_pid)
            if not handle:
                os._exit(0)
            kernel32.WaitForSingleObject(handle, 0xFFFFFFFF)  # INFINITE
            os._exit(0)
        while True:
            try:
                os.kill(parent_pid, 0)
            except OSError:
                os._exit(0)
            time.sleep(2)

    threading.Thread(target=watch, name="pob-headless-parent-watch", daemon=True).start()


def run_in_process(port: int, copy: WorkingCopy) -> int:
    """Run headless PoB + bridge in this process. Blocks until PoB exits.

    ctypes releases the GIL during the call, so Python threads (the parent
    watchdog) keep running while Lua loops.
    """
    import ctypes

    runtime_dir = copy.runtime.runtime_dir
    if hasattr(os, "add_dll_directory"):
        os.add_dll_directory(str(runtime_dir))
    os.environ.update(build_env(port, copy.path, runtime_dir))
    os.chdir(copy.path)

    lua = ctypes.CDLL(str(runtime_dir / "lua51.dll"))
    lua.luaL_newstate.restype = ctypes.c_void_p
    lua.luaL_openlibs.argtypes = [ctypes.c_void_p]
    lua.luaL_loadstring.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
    lua.lua_pcall.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int]
    lua.lua_tolstring.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
    lua.lua_tolstring.restype = ctypes.c_char_p

    state = lua.luaL_newstate()
    lua.luaL_openlibs(state)
    boot = build_boot_chunk(runtime_dir).encode("utf-8")
    if lua.luaL_loadstring(state, boot) or lua.lua_pcall(state, 0, 0, 0):
        msg = (lua.lua_tolstring(state, -1, None) or b"?").decode(errors="replace")
        print(f"[headless] Lua error: {msg}", file=sys.stderr)
        return 1
    return 0


# ---------------------------------------------------------------------------
# Starting / stopping (as a subprocess)
# ---------------------------------------------------------------------------

_PROCESSES: Dict[int, subprocess.Popen] = {}
_PROCESSES_LOCK = threading.Lock()


def port_is_free(port: int, host: str = "127.0.0.1") -> bool:
    """True if nothing is bound to host:port (checked by binding, never connecting)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((host, port))
        except OSError:
            return False
    return True


def _log_tail(path: Path, lines: int = 15) -> str:
    try:
        return "\n".join(path.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])
    except OSError:
        return "(no log)"


def _wait_for_bridge(port: int, proc: subprocess.Popen, log_path: Path, timeout: float) -> None:
    """Poll ping() until the bridge on ``port`` answers or the process dies."""
    try:
        from .client import PoBClient
    except ImportError:  # pragma: no cover
        from src.pob.client import PoBClient  # type: ignore

    deadline = time.monotonic() + timeout
    client = PoBClient(port=port, timeout=2.0)
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise HeadlessError(
                f"Headless PoB exited (code {proc.returncode}) before the bridge came up. "
                f"Log {log_path}:\n{_log_tail(log_path)}"
            )
        try:
            if client.ping().get("status") == "ok":
                return
        except Exception:  # noqa: BLE001 - not up yet
            pass
        time.sleep(0.5)
    raise HeadlessError(
        f"Headless PoB bridge did not answer on port {port} within {timeout:.0f} s. "
        f"Log {log_path}:\n{_log_tail(log_path)}"
    )


def start_headless(
    port: int = DEFAULT_HEADLESS_PORT,
    pob_path: Optional[Path] = None,
    timeout: float = 120.0,
    cache_dir: Optional[Path] = None,
) -> int:
    """Start a headless PoB bridge on ``port`` and return the port once it answers ping.

    The first run copies PoB's Lua tree (~450 MB, can take a minute); later
    runs reuse it until PoB updates. The process is stopped when this Python
    process exits, or earlier with ``stop_headless(port)``.

    Raises:
        HeadlessError: PoB not installed, stubs not found, port busy or
            reserved, or the bridge did not come up.
    """
    port = validate_port(port)
    with _PROCESSES_LOCK:
        existing = _PROCESSES.get(port)
    if existing is not None and existing.poll() is None:
        return port
    if not port_is_free(port):
        raise HeadlessError(f"Port {port} is already in use; pick another headless port.")

    copy = ensure_working_copy(pob_path, cache_dir)
    log_path = copy.path.parent / f"headless_{port}.log"
    cmd = [
        sys.executable,
        "-m",
        "src.pob.headless",
        "--port",
        str(port),
        "--no-refresh",
        "--parent-pid",
        str(os.getpid()),
    ]
    if pob_path is not None:
        cmd += ["--pob-path", str(pob_path)]
    if cache_dir is not None:
        cmd += ["--cache-dir", str(cache_dir)]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    with open(log_path, "wb") as log:
        proc = subprocess.Popen(
            cmd,
            cwd=str(REPO_ROOT),
            stdout=log,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            creationflags=flags,
        )
    with _PROCESSES_LOCK:
        _PROCESSES[port] = proc
    try:
        _wait_for_bridge(port, proc, log_path, timeout)
    except HeadlessError:
        stop_headless(port)
        raise
    logger.info("Headless PoB bridge up on port %d (pid %d)", port, proc.pid)
    return port


def stop_headless(port: int, timeout: float = 5.0) -> bool:
    """Stop the headless PoB this process started on ``port``. False if none."""
    with _PROCESSES_LOCK:
        proc = _PROCESSES.pop(port, None)
    if proc is None:
        return False
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
    return True


def running_headless() -> Dict[int, int]:
    """Headless bridges started by this process that are still alive: port -> pid."""
    with _PROCESSES_LOCK:
        return {p: proc.pid for p, proc in _PROCESSES.items() if proc.poll() is None}


@atexit.register
def _stop_all() -> None:
    for port in list(_PROCESSES):
        stop_headless(port)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run Path of Building (PoE2) headless with the MCP bridge (no window)."
    )
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help=f"bridge port (default: POB_BRIDGE_PORT or {DEFAULT_HEADLESS_PORT})",
    )
    parser.add_argument("--pob-path", type=Path, default=None, help="PoB install folder")
    parser.add_argument("--cache-dir", type=Path, default=None, help="working copy location")
    parser.add_argument(
        "--no-refresh",
        action="store_true",
        help="do not re-check the working copy (the caller just did)",
    )
    parser.add_argument("--parent-pid", type=int, default=None, help="exit when this process ends")
    args = parser.parse_args(argv)

    try:
        port = validate_port(args.port if args.port is not None else port_from_env())
        if args.no_refresh:
            cache_dir = Path(
                args.cache_dir or os.environ.get("POE2_MCP_POB_HEADLESS_CACHE") or DEFAULT_CACHE_DIR
            )
            copy = WorkingCopy(cache_dir / "tree", resolve_runtime(args.pob_path), False)
        else:
            copy = ensure_working_copy(args.pob_path, args.cache_dir)
    except HeadlessError as e:
        print(f"[headless] {e}", file=sys.stderr)
        return 2
    if args.parent_pid:
        _exit_when_parent_dies(args.parent_pid)
    print(f"[headless] starting PoB from {copy.path} on port {port}", file=sys.stderr, flush=True)
    return run_in_process(port, copy)


if __name__ == "__main__":
    sys.exit(main())

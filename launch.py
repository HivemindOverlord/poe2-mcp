#!/usr/bin/env python3
"""
PoE2 Build Optimizer - Quick Launch Script
Handles setup and launches the MCP server
"""

import asyncio
import builtins
import importlib
import importlib.util
import io
import json
import os
import site
import subprocess
import sys
from pathlib import Path

# Fix Windows encoding issues. reconfigure() keeps the same stream objects —
# rewrapping sys.stdout.buffer replaced the streams, which broke pytest's
# capture on import and risked detaching the MCP protocol channel (#157).
if sys.platform == 'win32':
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding='utf-8')
        except (AttributeError, io.UnsupportedOperation):
            pass

# Anchor every relative path (data/, cache/, logs/, .env, requirements.txt) to
# THIS script's directory. MCP clients launch us from an arbitrary, often
# unwritable CWD (Claude Desktop uses C:\WINDOWS\system32), so bare relative
# paths fail with Access Denied / FileNotFound (#157 follow-up).
ROOT_DIR = Path(__file__).resolve().parent


def print(*args, **kwargs):  # noqa: A001 — intentional module-level shadow
    """Route ALL launcher output to stderr (#157).

    When an MCP client (Claude Desktop) runs `python launch.py`, stdout IS
    the MCP protocol channel — banner text on stdout corrupts the JSON
    stream ("Unexpected end of JSON input" client-side). Shadowing print
    for this module keeps every human-readable line on stderr without
    touching the protocol.
    """
    kwargs.setdefault("file", sys.stderr)
    builtins.print(*args, **kwargs)

# Packages go here when the Python running us refuses an install (Homebrew and
# Debian mark theirs as "externally managed"). One folder per Python version:
# compiled packages don't load in another one.
PRIVATE_PACKAGES = ROOT_DIR / ".packages" / f"py{sys.version_info[0]}.{sys.version_info[1]}"


def activate_packages():
    """Make packages installed by this process importable without a restart.

    addsitedir also runs the .pth files in a folder. pywin32, which mcp needs
    on Windows, can't be imported until its .pth file has run.
    """
    folders = [Path(p) for p in site.getsitepackages()]
    folders += [Path(site.getusersitepackages()), PRIVATE_PACKAGES]
    for folder in folders:
        if folder.is_dir():
            site.addsitedir(str(folder))
    importlib.invalidate_caches()


if PRIVATE_PACKAGES.is_dir():
    activate_packages()

# Load .env into os.environ so launcher-level flags (POE2_MCP_AUTO_UPDATE,
# POE2_MCP_NO_CODE_CHECK, POE2_MCP_NO_DATA_FETCH) are picked up before any
# helper that uses os.environ.get(...). Pydantic settings load .env into
# the Settings object only, not into os.environ — those vars wouldn't be
# visible to subprocess-based helpers otherwise.
try:
    from dotenv import load_dotenv
    from src.settings_file import env_encoding
    load_dotenv(ROOT_DIR / ".env", encoding=env_encoding(ROOT_DIR / ".env"))
except ImportError:
    # python-dotenv is a regular dependency; if it's missing the deps
    # check below will report it. Don't crash here.
    pass
except (OSError, ValueError) as e:  # locked, or not text at all
    print(f"Could not read .env ({e}); using defaults")

# ANSI color codes for pretty output
class Colors:
    HEADER = '\033[95m'
    OKBLUE = '\033[94m'
    OKCYAN = '\033[96m'
    OKGREEN = '\033[92m'
    WARNING = '\033[93m'
    FAIL = '\033[91m'
    ENDC = '\033[0m'
    BOLD = '\033[1m'
    UNDERLINE = '\033[4m'


def print_header(text):
    """Print colored header"""
    print(f"\n{Colors.HEADER}{Colors.BOLD}{'=' * 60}{Colors.ENDC}")
    print(f"{Colors.HEADER}{Colors.BOLD}{text.center(60)}{Colors.ENDC}")
    print(f"{Colors.HEADER}{Colors.BOLD}{'=' * 60}{Colors.ENDC}\n")


def print_success(text):
    """Print success message"""
    print(f"{Colors.OKGREEN}✓ {text}{Colors.ENDC}")


def print_info(text):
    """Print info message"""
    print(f"{Colors.OKCYAN}ℹ {text}{Colors.ENDC}")


def print_warning(text):
    """Print warning message"""
    print(f"{Colors.WARNING}⚠ {text}{Colors.ENDC}")


def print_error(text):
    """Print error message"""
    print(f"{Colors.FAIL}✗ {text}{Colors.ENDC}")


def check_python_version():
    """Check if Python version is sufficient"""
    if sys.version_info < (3, 10):
        print_error(f"Python 3.10+ required. You have {sys.version}")
        return False
    print_success(f"Python {sys.version_info.major}.{sys.version_info.minor} detected")
    return True


# Import name of every package in requirements.txt. greenlet comes with
# sqlalchemy[asyncio], and is missing when plain sqlalchemy was installed.
REQUIRED_MODULES = [
    'mcp',
    'pydantic',
    'pydantic_settings',
    'sqlalchemy',
    'greenlet',
    'aiosqlite',
    'httpx',
    'bs4',
    'anthropic',
    'dotenv',
    'yaml',
]


def missing_modules():
    """Names from REQUIRED_MODULES that can't be found."""
    return [name for name in REQUIRED_MODULES if importlib.util.find_spec(name) is None]


def install_requirements(req_file):
    """Install requirements.txt; True when everything can be imported afterwards.

    stdout carries the MCP protocol and stdin holds the client's first message,
    so pip gets neither.
    """
    command = [
        sys.executable, '-m', 'pip', 'install',
        '--disable-pip-version-check', '--no-input', '-r', str(req_file),
    ]
    for extra in ([], ['--target', str(PRIVATE_PACKAGES)]):
        if extra:
            print_info(f"Trying again with a private folder: {PRIVATE_PACKAGES}")
        try:
            subprocess.run(
                command + extra, stdin=subprocess.DEVNULL, stdout=sys.stderr, check=True
            )
        except (subprocess.CalledProcessError, OSError) as e:
            print_warning(f"pip did not finish: {e}")
            continue
        activate_packages()
        if not missing_modules():
            return True
    return False


def check_dependencies():
    """Check that the required packages are there, and install them if not"""
    missing = missing_modules()
    if not missing:
        from src.library_versions import outdated

        old = outdated(ROOT_DIR / "requirements.txt")
        for library in old:
            print_warning(f"Library too old: {library}")
        if old:  # not upgraded here: other programs may share it
            req_file = ROOT_DIR / "requirements.txt"
            print_info(f'To update: "{sys.executable}" -m pip install -r "{req_file}"')
        else:
            print_success("All dependencies installed")
        return True

    print_warning(f"Missing packages: {', '.join(missing)}")
    # Anchored to THIS script's directory: clients launch us from elsewhere.
    req_file = ROOT_DIR / "requirements.txt"
    if not req_file.is_file():
        print_error(f"requirements.txt not found at {req_file}")
        return False
    print_info(f"Installing missing dependencies from {req_file} (first launch only)...")
    if install_requirements(req_file):
        print_success("Dependencies installed successfully")
        return True
    print_error("Failed to install dependencies")
    print_info(f'Please run: "{sys.executable}" -m pip install -r "{req_file}"')
    return False


def setup_directories():
    """Create necessary directories (anchored to the bundle root, not CWD).

    A single dir failing (e.g. read-only mount) is non-fatal: warn and keep
    going so the server still starts rather than crashing the whole launch.
    """
    from src.writable_paths import writable_dir

    for dir_name in ['data', 'cache', 'logs']:
        folder = writable_dir(dir_name)
        if folder == ROOT_DIR / dir_name:
            print_success(f"{dir_name}/ directory ready")
        elif folder:
            print_warning(f"Cannot write to {ROOT_DIR / dir_name}; using {folder}")
        else:
            print_warning(f"No writable folder for {dir_name}/ found; continuing without")


def check_env_file():
    """Check if .env file exists (anchored to the bundle root, not CWD)."""
    env_file = ROOT_DIR / '.env'
    if not env_file.exists():
        print_warning(".env file not found")
        print_info("Creating .env from template...")
        template = ROOT_DIR / '.env.example'
        if template.exists():
            import shutil
            try:
                shutil.copy(template, env_file)
                print_success("Created .env file")
                print_info("Please edit .env and add your API keys if you want AI features")
            except OSError as e:
                print_warning(f"Could not create .env ({e}); using defaults/env vars")
        else:
            print_warning("No .env.example template found")
    else:
        print_success(".env file exists")


async def initialize_database():
    """Initialize the database"""
    print_info("Initializing database...")
    try:
        from src.database.manager import DatabaseManager
        db = DatabaseManager()
        await db.initialize()
        print_success("Database initialized")
        await db.close()
        return True
    except Exception as e:
        print_error(f"Database initialization failed: {e}")
        return False


def show_welcome():
    """Show welcome message"""
    print_header("PoE2 Build Optimizer")
    print(f"{Colors.OKBLUE}")
    print("  An AI-powered Path of Exile 2 build optimization server")
    print("  Built with MCP (Model Context Protocol)")
    print(f"{Colors.ENDC}")
    print_info("This launcher will set up and start the MCP server")
    print()


def show_usage_instructions():
    """Show usage instructions"""
    print_header("Usage Instructions")

    print(f"{Colors.OKGREEN}{Colors.BOLD}Option 1: Use with Claude Desktop{Colors.ENDC}")
    print("Add this to your Claude Desktop MCP configuration:")
    print(f"{Colors.OKCYAN}")
    # Anchor to the repo, not CWD — MCP clients launch with arbitrary
    # working directories (Claude Desktop uses C:\WINDOWS\system32, #157)
    config = {
        "mcpServers": {
            "poe2-optimizer": {"command": "python", "args": [str(ROOT_DIR / "launch.py")]}
        }
    }
    print(json.dumps(config, indent=2, ensure_ascii=False))
    print(f"{Colors.ENDC}")

    print(f"\n{Colors.OKGREEN}{Colors.BOLD}Option 2: Run Standalone{Colors.ENDC}")
    print("The server is now running. Use the MCP protocol to interact with it.")

    print(f"\n{Colors.OKGREEN}{Colors.BOLD}Example Queries (in Claude Desktop):{Colors.ENDC}")
    print("  • Import this Path of Building code and review my build: eNrtW...")
    print("  • Which supports fit Fireball best?")
    print("  • What gear should I upgrade next?")
    print("  • Optimize my passive tree for survivability")

    print(f"\n{Colors.WARNING}Press Ctrl+C to stop the server{Colors.ENDC}\n")


async def start_mcp_server():
    """Start the MCP server"""
    print_info("Starting MCP server...")

    try:
        from src.mcp_server import main
        await main()
    except KeyboardInterrupt:
        print_info("\nShutting down server...")
    except Exception as e:
        print_error(f"Server error: {e}")
        import traceback
        traceback.print_exc()


def check_code_freshness():
    """Thin wrapper: delegate to src.launcher_helpers.check_code_freshness.

    The real logic lives in src/launcher_helpers.py (light module pattern)
    so it can be unit-tested without launch.py's import-time stdout wrap.
    """
    try:
        from src.launcher_helpers import check_code_freshness as _impl
    except ImportError:
        from launcher_helpers import check_code_freshness as _impl  # fallback
    _impl(
        print_success=print_success,
        print_warning=print_warning,
        print_info=print_info,
    )


def check_data_freshness():
    """Pull the latest game-data bundle from this repo's GitHub Releases.

    Resolves #53: pip-installed users get usable data without a manual
    extraction step. Honors POE2_MCP_NO_DATA_FETCH=1 for users running
    their own local extraction.

    Failure here is non-fatal — the server still starts with whatever data
    is already on disk (possibly stale). Errors are surfaced as warnings.
    """
    try:
        from src.data.data_distributor import ensure_data_current
    except Exception as e:
        print_warning(f"data_distributor unavailable ({e}); skipping freshness check")
        return
    try:
        ok, msg = ensure_data_current()
        if ok:
            print_success(f"Game data: {msg}")
        else:
            print_warning(f"Game data: {msg} (continuing with local data)")
    except Exception as e:
        print_warning(f"Data freshness check raised {type(e).__name__}: {e}; continuing")


async def main():
    """Main launcher function"""
    show_welcome()

    # Pre-flight checks
    print_header("Pre-flight Checks")

    if not check_python_version():
        sys.exit(1)

    # Code freshness check (may fast-forward main; runs BEFORE deps so any new
    # requirements introduced by the update get installed on this same launch).
    check_code_freshness()

    if not check_dependencies():
        print_error("Please install dependencies first")
        sys.exit(1)

    setup_directories()
    check_env_file()

    # Game data freshness check (downloads bundle from GitHub Releases if needed)
    print_header("Game Data")
    from src.data.image_data import fill
    added = fill()  # containers only
    if added:
        print_success(f"Added {added} file(s) from the image to the data folder")
    check_data_freshness()

    # Initialize database
    print_header("Database Setup")
    if not await initialize_database():
        print_warning("Database initialization failed, but continuing...")

    # Show instructions
    show_usage_instructions()

    # Start server
    print_header("Starting Server")
    await start_mcp_server()


def stop_on_sigterm():
    """Let `docker stop` end the server at once.

    The first process of a container ignores this signal unless it has a
    handler, so Docker waited 10 s and then killed it.
    """
    if os.getpid() == 1:
        import signal

        signal.signal(signal.SIGTERM, lambda *_: os._exit(0))


if __name__ == "__main__":
    stop_on_sigterm()
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print(f"\n{Colors.OKGREEN}Goodbye!{Colors.ENDC}")
    except Exception as e:
        print_error(f"Fatal error: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)

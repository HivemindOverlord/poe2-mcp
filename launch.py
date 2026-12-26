#!/usr/bin/env python3
"""
PoE2 Build Optimizer - Quick Launch Script
Handles setup and launches the MCP server
"""

import builtins
import os
import sys
import io
import asyncio
import json
import subprocess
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

# Load .env into os.environ so launcher-level flags (POE2_MCP_AUTO_UPDATE,
# POE2_MCP_NO_CODE_CHECK, POE2_MCP_NO_DATA_FETCH) are picked up before any
# helper that uses os.environ.get(...). Pydantic settings load .env into
# the Settings object only, not into os.environ — those vars wouldn't be
# visible to subprocess-based helpers otherwise.
try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).parent / ".env")
except ImportError:
    # python-dotenv is a regular dependency; if it's missing the deps
    # check below will report it. Don't crash here.
    pass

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
    if sys.version_info < (3, 9):
        print_error(f"Python 3.9+ required. You have {sys.version}")
        return False
    print_success(f"Python {sys.version_info.major}.{sys.version_info.minor} detected")
    return True


def check_dependencies():
    """Check if required packages are installed"""
    required_packages = [
        'fastapi',
        'uvicorn',
        'sqlalchemy',
        'httpx',
        'pydantic',
        'mcp'
    ]

    missing = []
    for package in required_packages:
        try:
            __import__(package)
        except ImportError:
            missing.append(package)

    if missing:
        print_warning(f"Missing packages: {', '.join(missing)}")
        # Anchor requirements.txt to THIS script's directory, not the CWD.
        # Claude Desktop launches the .mcpb from a foreign working directory,
        # so a bare 'requirements.txt' isn't found and the auto-install dies
        # with "Could not open requirements file" (server disconnects).
        req_file = ROOT_DIR / "requirements.txt"
        if not req_file.is_file():
            print_error(f"requirements.txt not found at {req_file}")
            print_info(f"Please run: pip install -r \"{req_file}\"")
            return False
        print_info(f"Installing missing dependencies from {req_file}...")
        try:
            subprocess.check_call([
                sys.executable,
                '-m',
                'pip',
                'install',
                '-r',
                str(req_file),
            ])
            print_success("Dependencies installed successfully")
            return True
        except subprocess.CalledProcessError:
            print_error("Failed to install dependencies")
            print_info(f"Please run: pip install -r \"{req_file}\"")
            return False
    else:
        print_success("All dependencies installed")
        return True


def setup_directories():
    """Create necessary directories (anchored to the bundle root, not CWD).

    A single dir failing (e.g. read-only mount) is non-fatal: warn and keep
    going so the server still starts rather than crashing the whole launch.
    """
    for dir_name in ['data', 'cache', 'logs']:
        dir_path = ROOT_DIR / dir_name
        if dir_path.exists():
            print_info(f"{dir_name}/ directory exists")
            continue
        try:
            dir_path.mkdir(parents=True, exist_ok=True)
            print_success(f"Created {dir_name}/ directory")
        except OSError as e:
            print_warning(f"Could not create {dir_path} ({e}); continuing")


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
    print("  • Analyze my PoE2 character: AccountName/CharacterName")
    print("  • How can I increase my DPS?")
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
        return

    # Code freshness check (may fast-forward main; runs BEFORE deps so any new
    # requirements introduced by the update get installed on this same launch).
    check_code_freshness()

    if not check_dependencies():
        print_error("Please install dependencies first")
        return

    setup_directories()
    check_env_file()

    # Game data freshness check (downloads bundle from GitHub Releases if needed)
    print_header("Game Data")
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


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print(f"\n{Colors.OKGREEN}Goodbye!{Colors.ENDC}")
    except Exception as e:
        print_error(f"Fatal error: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)

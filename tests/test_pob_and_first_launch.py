"""A first launch on a Python with none of our packages.

The .mcpb bundle starts launch.py on whatever Python the user has. launch.py
installs the packages and must then serve MCP in the same process.
"""

import ast
import re
import subprocess
import sys
import venv
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
# Import name -> package name, where they differ.
PACKAGE_NAMES = {
    "bs4": "beautifulsoup4",
    "dotenv": "python-dotenv",
    "yaml": "pyyaml",
    "pydantic_settings": "pydantic-settings",
    "greenlet": "sqlalchemy",  # from the [asyncio] extra
}


def read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def requirements() -> set[str]:
    lines = (line.split("  #")[0].strip() for line in read("requirements.txt").splitlines())
    return {line for line in lines if line and not line.startswith("#")}


def package_name(requirement: str) -> str:
    return re.split(r"[\[<>=!~ ]", requirement)[0].lower()


def test_requirements_match_pyproject():
    block = re.search(r"^dependencies = \[\n(.*?)^\]", read("pyproject.toml"), re.M | re.S)
    assert set(re.findall(r'^\s+"([^"]+)"', block.group(1), re.M)) == requirements()


def test_every_import_the_server_needs_is_required():
    needed = set()
    for path in (ROOT / "src").rglob("*.py"):
        for node in ast.parse(path.read_text(encoding="utf-8")).body:
            if isinstance(node, ast.Import):
                needed |= {alias.name.split(".")[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom) and not node.level:
                needed.add(node.module.split(".")[0])
    needed -= set(sys.stdlib_module_names) | {"src"}
    packages = {package_name(r) for r in requirements()}
    assert {PACKAGE_NAMES.get(name, name) for name in needed} <= packages


def test_launcher_checks_every_requirement():
    import launch

    checked = {PACKAGE_NAMES.get(name, name) for name in launch.REQUIRED_MODULES}
    assert checked == {package_name(r) for r in requirements()}


@pytest.fixture(scope="module")
def empty_python(tmp_path_factory):
    """A venv with only pip, and a wheel that needs its .pth file, like pywin32."""
    base = tmp_path_factory.mktemp("first_launch")
    venv.create(base / "venv", with_pip=True)
    python = base / "venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")

    wheel = base / "needs_pth-1.0-py3-none-any.whl"
    info = "needs_pth-1.0.dist-info"
    files = {
        "needs_pth.pth": "needs_pth_lib\n",
        "needs_pth_lib/needs_pth_module.py": "",
        f"{info}/METADATA": "Metadata-Version: 2.1\nName: needs-pth\nVersion: 1.0\n",
        f"{info}/WHEEL": "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
    }
    record = "".join(f"{name},,\n" for name in [*files, f"{info}/RECORD"])
    with zipfile.ZipFile(wheel, "w") as archive:
        for name, text in {**files, f"{info}/RECORD": record}.items():
            archive.writestr(name, text)
    (base / "requirements.txt").write_text(wheel.as_posix(), encoding="utf-8")
    return python, base


@pytest.mark.parametrize("refused", [False, True], ids=["installs", "install_refused"])
def test_first_launch_installs_and_keeps_the_protocol_clean(empty_python, tmp_path, refused):
    python, base = empty_python
    code = f"""
import subprocess, sys
sys.path.insert(0, {str(ROOT)!r})
import launch
from pathlib import Path
launch.ROOT_DIR = Path({str(base)!r})
launch.PRIVATE_PACKAGES = Path({str(tmp_path / "private")!r})
launch.REQUIRED_MODULES = ["needs_pth_module"]
real_run = subprocess.run
def refuse(command, **kwargs):
    if "--target" not in command:
        raise subprocess.CalledProcessError(1, command)
    return real_run(command, **kwargs)
if {refused}:
    subprocess.run = refuse
assert launch.missing_modules() == ["needs_pth_module"]
assert launch.check_dependencies()
import needs_pth_module
print(sys.stdin.read(), file=sys.stdout)
"""
    result = subprocess.run(
        [str(python), "-c", code],
        input="first message",
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    # Nothing from pip on stdout, and the client's first message is still there.
    assert result.stdout.strip() == "first message"
    assert (tmp_path / "private").is_dir() == refused
    subprocess.run([str(python), "-m", "pip", "uninstall", "-qy", "needs-pth"], check=False)


def test_failed_setup_exits_with_an_error(monkeypatch):
    import asyncio

    import launch

    monkeypatch.setattr(launch, "check_code_freshness", lambda: None)
    monkeypatch.setattr(launch, "check_dependencies", lambda: False)
    with pytest.raises(SystemExit) as stopped:
        asyncio.run(launch.main())
    assert stopped.value.code == 1


def test_python_version_is_the_same_everywhere():
    version = re.search(r'requires-python = ">=([\d.]+)"', read("pyproject.toml")).group(1)
    assert version == "3.10"  # what the mcp package needs
    for name in ("README.md", "launch.py", "mcpb_bundle/README.md", "docs/DEVELOPMENT.md"):
        assert set(re.findall(r"(?:Python |python-|# )(3\.\d+)(?:\+| or higher)", read(name))) == {
            version
        }, name


def test_readme_lists_the_registered_tools():
    registered = set(re.findall(r'\n {20}name="(\w+)"', read("src/mcp_server.py")))
    listed = set(re.findall(r"^\| `(\w+)` \|", read("README.md"), re.M))
    assert registered and registered == listed & registered
    assert "releases/latest)" not in read("README.md")  # that is the data release

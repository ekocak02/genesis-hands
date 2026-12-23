"""Verify offline HANDS archives and the installed base CLI on Linux."""

from email.parser import BytesParser
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import zipfile


SOURCE = Path(__file__).resolve().parents[1]
UV = ["uv", "--offline", "--no-cache", "--no-config", "--no-python-downloads"]


def verify_archives(wheel, sdist, root, env):
    configuration = tomllib.loads((SOURCE / "pyproject.toml").read_text(encoding="utf-8"))
    project = configuration["project"]
    with tarfile.open(sdist) as archive:
        archive.extractall(root / "source", filter="data")
    unpacked, = (root / "source").iterdir()
    for name in ("LICENSE", "README.md", "SKILL.md", "examples/workshop_demo.py",
                 "examples/check_workbench.py", "tests/suite_required.txt", "tests/workbench_required.txt",
                 "tests/check_package.py", "tests/check_suite.py"):
        assert (unpacked / name).read_bytes() == (SOURCE / name).read_bytes(), name
    assert tomllib.loads((unpacked / "pyproject.toml").read_text(encoding="utf-8")) == configuration
    for path in (SOURCE / "tests").glob("test_*.py"):
        assert (unpacked / "tests" / path.name).read_bytes() == path.read_bytes(), path.name

    rebuild = root / "rebuild"
    subprocess.run([*UV, "build", "--wheel", "--out-dir", rebuild, unpacked], check=True, cwd=root, env=env)
    rebuilt, = rebuild.glob("*.whl")
    assert rebuilt.read_bytes() == wheel.read_bytes(), "wheel rebuilt from the sdist differs"

    with zipfile.ZipFile(wheel) as archive:
        metadata, = (name for name in archive.namelist() if name.endswith(".dist-info/METADATA"))
        info = BytesParser().parsebytes(archive.read(metadata))
        assert info["Name"] == "genesis-hands"
        assert info["Version"] == project["version"]
        assert info["License-Expression"] == "MIT"
        assert info.get_all("License-File") == ["LICENSE"]
        assert info["Requires-Python"] == ">=3.11"
        assert set(info.get_all("Provides-Extra", [])) == {"browser", "documents", "media"}
        assert project["dependencies"] == []
        extras = project["optional-dependencies"]
        assert all(extras.values()), "an optional extra has no dependencies"
        expected_requirements = {f"{requirement.lower()} ; extra == '{extra}'"
                                 for extra, requirements in extras.items()
                                 for requirement in requirements}
        assert set(info.get_all("Requires-Dist", [])) == expected_requirements
        license_path = metadata.removesuffix("METADATA") + "licenses/LICENSE"
        assert archive.read(license_path) == (SOURCE / "LICENSE").read_bytes()
        for path in (SOURCE / "genesis_hands").rglob("*.py"):
            assert archive.read(path.relative_to(SOURCE).as_posix()) == path.read_bytes(), path
        assert archive.read("genesis_hands/workshop/SKILL.md") == (SOURCE / "SKILL.md").read_bytes()
        documents = "genesis_hands/skill_documents/SKILL.md"
        assert archive.read(documents) == (SOURCE / documents).read_bytes()


def verify_install(wheel, root, env):
    venv = root / "venv"
    python = venv / "bin/python"
    subprocess.run([*UV, "venv", "--python", sys.executable, venv], check=True, cwd=root, env=env)
    subprocess.run([*UV, "pip", "install", "--python", python, "--no-index", "--no-deps", wheel],
                   check=True, cwd=root, env=env)
    cli = venv / "bin/genesis-hands"
    # Installed imports and distribution inventory must come from the fresh venv.
    subprocess.run([python, "-IB", "-c", "import genesis_hands, sys; "
                    "from importlib.metadata import distributions; from pathlib import Path; "
                    "assert sys.prefix != sys.base_prefix; "
                    "assert Path(genesis_hands.__file__).is_relative_to(sys.prefix); "
                    "assert [d.metadata['Name'] for d in distributions()] == ['genesis-hands']"],
                   check=True, cwd=root, env=env)

    def invoke(command, payload, *flags, entry=(cli,), code=0):
        result = subprocess.run([*entry, command, *flags], input=json.dumps(payload), text=True,
                                capture_output=True, cwd=root, env=env, timeout=30)
        assert result.returncode == code, (result.returncode, result.stdout, result.stderr)
        return json.loads(result.stdout)

    module = (python, "-IB", "-m", "genesis_hands")
    catalog = invoke("catalog", {})
    assert catalog == invoke("catalog", {}, entry=module)
    assert catalog["status"] == "candidate" and catalog["tools"]
    assert {tool["provider"] for tool in catalog["tools"]} >= {"csv-orders", "office.offer"}
    assert all(not tool["host_selected"] and not tool["runtime_verified"] for tool in catalog["tools"])

    # Exercise authorization, read-only preview, verified effect, replay and undo.
    workspace = root / "work"
    workspace.mkdir()
    policy = root / "host.json"
    policy.write_text(json.dumps({"root": str(workspace), "allow_new": True,
                                  "allow_originals": True, "providers": []}), encoding="utf-8")
    host = ("--host-config", str(policy))
    report = workspace / "report.txt"
    request = {"key": "create", "operations": [{"op": "write", "path": report.name, "text": "Checked\n"}]}
    denied = invoke("preview", request, code=1)
    assert denied["error"]["code"] == "host_policy_required"
    plan = invoke("preview", request, *host)
    assert plan["requires_approval"] is False and not list(workspace.iterdir())
    receipt = invoke("apply", plan, *host)
    assert receipt["status"] == "completed" and receipt["verification"]["read_after_write"] is True
    assert report.read_text(encoding="utf-8") == "Checked\n"
    assert invoke("apply", plan, *host) == receipt
    assert invoke("status", {"key": "create"}, *host, entry=module)["status"] == "completed"

    undo = invoke("preview-undo", {"key": "create"}, *host)
    assert undo["requires_approval"] is True
    assert invoke("apply", undo, *host, code=1)["error"]["code"] == "approval_required"
    assert report.read_text(encoding="utf-8") == "Checked\n"
    restored = invoke("apply", undo, *host, "--confirm", undo["approval"])
    assert restored["status"] == "undone" and restored["verification"]["read_after_write"] is True
    assert not report.exists()
    assert invoke("status", {"key": "create"}, *host)["status"] == "undone"

    subprocess.run([*UV, "pip", "uninstall", "--python", python, "genesis-hands"],
                   check=True, cwd=root, env=env)
    assert not cli.exists()
    subprocess.run([python, "-IB", "-c", "import importlib.util; "
                    "assert importlib.util.find_spec('genesis_hands') is None"],
                   check=True, cwd=root, env=env)


def main():
    if not __debug__:
        raise SystemExit("Package checks require assertions enabled")
    assert subprocess.check_output(["uv", "--version"], text=True).split()[1] == "0.12.19"
    env = os.environ.copy()
    for key in ("PYTHONPATH", "PYTHONHOME", "PYTHONOPTIMIZE", "VIRTUAL_ENV"):
        env.pop(key, None)
    with tempfile.TemporaryDirectory(prefix="hands-package-") as directory:
        root = Path(directory).resolve()
        env["HOME"] = str(root)
        output = root / "dist"
        for kind in ("--wheel", "--sdist"):
            subprocess.run([*UV, "build", kind, "--out-dir", output, SOURCE], check=True, cwd=root, env=env)
        wheel, = output.glob("*.whl")
        sdist, = output.glob("*.tar.gz")
        verify_archives(wheel, sdist, root, env)
        verify_install(wheel, root, env)
        print(f"Verified {wheel.name}, {sdist.name}, MIT metadata, and the dependency-free installed CLI lifecycle")


if __name__ == "__main__":
    main()

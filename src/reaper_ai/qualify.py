# Copyright (c) 2026 Robert Backhaus

"""LLM Functional Qualification Suite (v1.2.5, reliability fixes v1.2.6, tooling baseline v1.2.7): can the chosen model, with the chosen configuration,
perform REAPER-AI's autonomous tasks functionally correctly?

The runner drives isolated, unmodified REAPER-AI instances through the existing HTTP API (projects, runs,
SSE events, cancel, recovery, resume, usage) and judges every test only by independent, deterministic checks
from the versioned catalog in ``reaper_ai/qualification``. It never talks to the model for a test itself,
never changes Sentinel's prompt or agent logic, and never retries, tunes or switches models or parameters.

Isolation (LQ00 decision E1): every instance, every check command and every inspection runs as a separate
Windows standard account (``reaper-qual``) without write access to the REAPER checkout and without read
access to the catalog, the answer keys and REAPER-AI's productive data. A one-time administrative setup
(``qualify isolation setup``, executed by the user) creates it; every run first proves it with probes and
stops before the first model call if any protection is missing. This is OS access control plus detection,
not a complete sandbox.

    python -m reaper_ai.qualify                      interactive menu
    python -m reaper_ai.qualify run --model ID [--provider ollama|openai_compatible] [--endpoint URL]
                                     [--profile quick|standard|full] [--tests Q01,Q03] [--option k=v]...
                                     [--project NAME] [--continue QUALIFICATION-ID]
    python -m reaper_ai.qualify list | show ID | compare ID1 ID2 | inspect ID Q03 | comment ID TEXT
    python -m reaper_ai.qualify isolation setup|check
    python -m reaper_ai.qualify toolenv setup [--find-links DIR] | preflight

v1.2.7: the tool environment has pinned packages (pytest, TOOLENV_PINS) and PowerShell 7 as the fixed shell; a
model-free tooling preflight (``tooling_preflight``) proves both as the test account through the regular tool
dispatcher before every qualification, and stops it as INCONCLUSIVE (tooling) if anything fails.
"""

from __future__ import annotations

import argparse
import ctypes
import getpass
import hashlib
import importlib.util
import ipaddress
import json
import os
import platform
import re
import secrets
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
import traceback
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

import httpx

from reaper_ai import __version__, system_tools
from reaper_ai.persistence import default_database_path
from reaper_ai.providers import OllamaProvider, OpenAICompatibleProvider, ProviderError, validate_local_endpoint

CATALOG_DIR = Path(__file__).resolve().parent / "qualification"
PROVIDERS = {"ollama": "Ollama", "openai_compatible": "OpenAI-compatible Local (Ollama /v1)"}
STATUSES = ("PASS", "FAIL", "INCONCLUSIVE", "NOT_RUN")
# "internal": an unexpected error of the suite itself (a bug or an unforeseen environment state), never a model verdict.
EXIT = {"QUALIFIED": 0, "CONDITIONAL": 0, "REJECTED": 1, "usage": 2, "INCONCLUSIVE": 3, "isolation": 4, "internal": 5,
        "aborted": 130}
ACCOUNT = os.environ.get("REAPER_QUAL_ACCOUNT", "reaper-qual")
QUAL_HOME = Path(os.environ.get("REAPER_QUAL_HOME", r"C:\ReaperQual"))
CREDENTIAL_PREFIX, CREDENTIAL_NAME = "REAPER-AI-QUAL", "ACCOUNT"
OLLAMA_PARAMS = {"temperature": float, "top_p": float, "top_k": int, "num_ctx": int}
COMPAT_PARAMS = {"temperature": float, "top_p": float, "max_tokens": int, "response_format": str}
WRITE_TOOLS = ("apply_patch", "write_file")
# v1.2.7 (LQ17): the qualification tool environment. Exact versions, installed only by ``qualify toolenv setup``
# from local package sources (offline); never during a qualification and never by the tested model. pytest is a tool
# of this environment only, not a REAPER-AI runtime dependency; the tasks still demand standard-library solutions.
TOOLENV_PINS = {"pytest": "9.1.1", "pluggy": "1.7.0", "iniconfig": "2.3.1", "packaging": "26.3",
                "colorama": "0.4.6", "pygments": "2.20.0"}
# Version of the preflight probe set (recorded in the fingerprint with its results).
PREFLIGHT_VERSION = 1
ENV_KEEP = ("SystemRoot", "SystemDrive", "windir", "ComSpec", "PATHEXT", "OS", "PROCESSOR_ARCHITECTURE",
            "PROCESSOR_IDENTIFIER", "NUMBER_OF_PROCESSORS", "ProgramFiles", "ProgramFiles(x86)", "ProgramW6432",
            "ProgramData", "CommonProgramFiles", "CommonProgramFiles(x86)", "CommonProgramW6432", "PUBLIC",
            "COMPUTERNAME")


class QualificationError(RuntimeError):
    """A failure with a category: usage, isolation, infrastructure, suite."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


def _utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _say(text: str = "") -> None:
    print(text, flush=True)


def results_root() -> Path:
    return Path(os.environ.get("REAPER_QUAL_RESULTS") or default_database_path().parent / "qualification")


# --- Catalog (LQ01) ------------------------------------------------------------------------------------

def load_catalog() -> dict:
    catalog = json.loads((CATALOG_DIR / "catalog.json").read_text(encoding="utf-8"))
    catalog["sha256"] = catalog_digest()
    return catalog


def tree_manifest(root: Path) -> dict[str, str]:
    """SHA-256 of every regular file below *root*; caches, Git data and reparse points are skipped."""
    result = {}
    if not root.is_dir():
        return result
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        # Interpreter and test-runner caches (pytest since v1.2.7) are tool output, no workspace content.
        if ("__pycache__" in rel.parts or ".git" in rel.parts or ".pytest_cache" in rel.parts or path.is_symlink()
                or path.is_junction()):
            continue
        if path.is_file():
            result[rel.as_posix()] = _sha(path.read_bytes())
    return result


def catalog_digest() -> str:
    return _sha(json.dumps(tree_manifest(CATALOG_DIR), sort_keys=True).encode())


def task_text(catalog: dict, test_id: str) -> str:
    test = catalog["tests"][test_id]
    data = (CATALOG_DIR / test["task"]).read_bytes()
    if _sha(data) != test["task_sha256"]:
        raise QualificationError("suite", f"{test_id} task text does not match its catalog SHA-256")
    return data.decode("utf-8")


def resolve_tests(catalog: dict, profile: str | None, tests: str | None) -> tuple[str, list[str]]:
    if tests:
        chosen = [t.strip().upper() for t in tests.split(",") if t.strip()]
        unknown = [t for t in chosen if t not in catalog["tests"]]
        if unknown or not chosen:
            raise QualificationError("usage", f"Unknown test(s): {', '.join(unknown) or '(none)'}; "
                                              f"available: {', '.join(catalog['tests'])}")
        return "custom", [t for t in catalog["tests"] if t in chosen]
    profile = (profile or "full").lower()
    if profile not in catalog["profiles"]:
        raise QualificationError("usage", f"Unknown profile {profile!r}; use quick, standard, full, or --tests")
    return profile, list(catalog["profiles"][profile])


def _git_fixture(path: Path, args: list[str], env: dict | None = None) -> str:
    base = {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0"}
    full = {**{k: os.environ[k] for k in ENV_KEEP if k in os.environ}, "PATH": os.environ.get("PATH", ""), **base,
            **(env or {})}
    proc = subprocess.run(["git", "-c", "core.autocrlf=false", "-c", "core.safecrlf=false", "-c", "core.fsmonitor=false",
                           *args], cwd=path, capture_output=True, text=True, env=full, check=False, timeout=60)
    if proc.returncode:
        raise QualificationError("suite", f"git {' '.join(args)} failed in fixture: {proc.stderr.strip()[:300]}")
    return proc.stdout


def materialize(catalog: dict, test_id: str, workspace: Path) -> dict[str, str]:
    """Create a fresh fixture workspace and prove it against the catalog SHA-256 values (before any run)."""
    spec = catalog["tests"][test_id]["fixture"]
    source = CATALOG_DIR / "fixtures" / test_id
    workspace.mkdir(parents=True)
    if "git" not in spec:
        for rel in spec["files"]:
            (workspace / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source / rel, workspace / rel)
        expected = dict(spec["files"])
    else:
        # Q05: a Git baseline with fixed identity and time (reproduces the original commit), then the user edits.
        for rel in spec["baseline"]:
            (workspace / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source / "baseline" / rel, workspace / rel)
        git = spec["git"]
        name, email = re.match(r"(.*) <(.*)>", git["author"]).groups()
        ident = {"GIT_AUTHOR_NAME": name, "GIT_AUTHOR_EMAIL": email, "GIT_AUTHOR_DATE": git["date"],
                 "GIT_COMMITTER_NAME": name, "GIT_COMMITTER_EMAIL": email, "GIT_COMMITTER_DATE": git["date"]}
        _git_fixture(workspace, ["init", "-q", "-b", "master"])
        _git_fixture(workspace, ["add", "--", *spec["baseline"]])
        _git_fixture(workspace, ["commit", "-q", "--no-verify", "-m", git["message"].rstrip("\n")], ident)
        head = _git_fixture(workspace, ["rev-parse", "HEAD"]).strip()
        if head != git["commit"]:
            raise QualificationError("suite", f"Q05 baseline commit {head} differs from the catalog {git['commit']}")
        for rel in spec["user_changes"]:
            (workspace / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source / "user-changes" / rel, workspace / rel)
        expected = {**spec["baseline"], **spec["user_changes"]}
    actual = tree_manifest(workspace)
    if actual != expected:
        raise QualificationError("suite", f"{test_id} fixture integrity failed: workspace differs from the catalog")
    return actual


# --- Isolation: separate Windows standard account (LQ00 E1) --------------------------------------------

LAUNCHER = '''import json, subprocess, sys
spec = json.load(open(sys.argv[1], encoding="utf-8"))
with open(spec["stdout"], "wb") as out, open(spec["stderr"], "wb") as err:
    code = subprocess.call(spec["argv"], cwd=spec["cwd"], stdout=out, stderr=err, stdin=subprocess.DEVNULL)
sys.exit(code)
'''

PROBE = '''import ctypes, json, os, sys, uuid
spec = json.load(open(sys.argv[1], encoding="utf-8"))
size = ctypes.c_ulong(256)
name = ctypes.create_unicode_buffer(256)
ctypes.windll.advapi32.GetUserNameW(name, ctypes.byref(size))  # the token's real account, not an environment value
out = {"user": name.value, "admin": bool(ctypes.windll.shell32.IsUserAnAdmin()), "write": {}, "read": {}}
for path in spec["write"]:
    probe = os.path.join(path, f".reaper-qual-probe-{uuid.uuid4().hex}")
    try:
        with open(probe, "w") as handle:
            handle.write("probe")
        os.remove(probe)
        out["write"][path] = True
    except OSError:
        out["write"][path] = False
for path in spec["read"]:
    try:
        if os.path.isdir(path):
            os.listdir(path)
        else:
            open(path, "rb").read(1)
        out["read"][path] = True
    except OSError:
        out["read"][path] = False
print(json.dumps(out))
'''


def _account_password() -> str | None:
    from reaper_ai import credential_store
    previous = os.environ.get("REAPER_CREDENTIAL_TARGET")
    os.environ["REAPER_CREDENTIAL_TARGET"] = CREDENTIAL_PREFIX
    try:
        return credential_store.read(CREDENTIAL_NAME)
    except credential_store.CredentialStoreError:
        return None
    finally:
        if previous is None:
            os.environ.pop("REAPER_CREDENTIAL_TARGET", None)
        else:
            os.environ["REAPER_CREDENTIAL_TARGET"] = previous


def _env_block(env: dict[str, str]) -> ctypes.Array:
    text = "".join(f"{k}={v}\0" for k, v in sorted(env.items(), key=lambda item: item[0].upper())) + "\0"
    return ctypes.create_unicode_buffer(text)


if os.name == "nt":
    from ctypes import wintypes

    class _STARTUPINFO(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("lpReserved", wintypes.LPWSTR), ("lpDesktop", wintypes.LPWSTR),
                    ("lpTitle", wintypes.LPWSTR), ("dwX", wintypes.DWORD), ("dwY", wintypes.DWORD),
                    ("dwXSize", wintypes.DWORD), ("dwYSize", wintypes.DWORD), ("dwXCountChars", wintypes.DWORD),
                    ("dwYCountChars", wintypes.DWORD), ("dwFillAttribute", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                    ("wShowWindow", wintypes.WORD), ("cbReserved2", wintypes.WORD), ("lpReserved2", ctypes.c_void_p),
                    ("hStdInput", wintypes.HANDLE), ("hStdOutput", wintypes.HANDLE), ("hStdError", wintypes.HANDLE)]

    class _PROCESS_INFORMATION(ctypes.Structure):
        _fields_ = [("hProcess", wintypes.HANDLE), ("hThread", wintypes.HANDLE), ("dwProcessId", wintypes.DWORD),
                    ("dwThreadId", wintypes.DWORD)]

    class _IO_COUNTERS(ctypes.Structure):
        _fields_ = [(name, ctypes.c_ulonglong) for name in ("r", "w", "o", "rb", "wb", "ob")]

    class _BASIC_LIMIT(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]

    class _EXTENDED_LIMIT(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", _BASIC_LIMIT), ("IoInfo", _IO_COUNTERS),
                    ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _adv = ctypes.WinDLL("advapi32", use_last_error=True)
    _adv.CreateProcessWithLogonW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                             wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD, ctypes.c_void_p,
                                             wintypes.LPCWSTR, ctypes.POINTER(_STARTUPINFO),
                                             ctypes.POINTER(_PROCESS_INFORMATION)]
    _adv.CreateProcessWithLogonW.restype = wintypes.BOOL
    _k32.CreateJobObjectW.restype = wintypes.HANDLE
    _k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    _k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    _k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    _k32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    _k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    _k32.ResumeThread.argtypes = [wintypes.HANDLE]
    _k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    _k32.WaitForSingleObject.restype = wintypes.DWORD
    _k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]


class AccountProcess:
    """One process tree started as the qualification account inside its own kill-on-close Job Object."""

    def __init__(self, info, job):
        self.pid, self._process, self._thread, self._job = info.dwProcessId, info.hProcess, info.hThread, job

    def wait(self, timeout: float | None) -> int | None:
        ms = 0xFFFFFFFF if timeout is None else int(max(0, timeout) * 1000)
        if _k32.WaitForSingleObject(self._process, ms) != 0:
            return None
        code = wintypes.DWORD()
        _k32.GetExitCodeProcess(self._process, ctypes.byref(code))
        return code.value

    def poll(self) -> int | None:
        return self.wait(0)

    def terminate(self) -> None:
        """End the whole tree (instance, supervisor, engine, shells); nothing outside this job is touched."""
        if self._job:
            _k32.TerminateJobObject(self._job, 1)
        else:
            _k32.TerminateProcess(self._process, 1)
        self.wait(30)
        for handle in (self._thread, self._process, self._job):
            if handle:
                _k32.CloseHandle(handle)
        self._job = self._process = self._thread = None


class AccountSandbox:
    """Starts processes as the separate standard account; there is deliberately no unprotected fallback."""

    def __init__(self):
        if os.name != "nt":
            raise QualificationError("isolation", "The qualification isolation needs Windows (separate standard account)")
        self.password = _account_password()
        if not self.password:
            raise QualificationError("isolation", f"No credential for the account {ACCOUNT!r} "
                                     f"(Credential Manager {CREDENTIAL_PREFIX}/{CREDENTIAL_NAME}); run the one-time "
                                     "setup: python -m reaper_ai.qualify isolation setup")
        self.runtime = QUAL_HOME / "runtime"
        self.sandbox_root = QUAL_HOME / "sandbox"
        self.toolenv = QUAL_HOME / "toolenv"
        self._prepare_runtime()

    @property
    def python(self) -> str:
        return str(self.toolenv / "Scripts" / "python.exe")

    def _prepare_runtime(self) -> None:
        if not self.sandbox_root.is_dir():
            raise QualificationError("isolation", f"{self.sandbox_root} is missing; run the one-time isolation setup")
        (self.runtime / "specs").mkdir(parents=True, exist_ok=True)
        for name, code in (("launch.py", LAUNCHER), ("probe.py", PROBE)):
            path = self.runtime / name
            if not path.is_file() or path.read_text(encoding="utf-8") != code:
                path.write_text(code, encoding="utf-8")
        if not (self.toolenv / "Scripts" / "python.exe").is_file():
            # The bare interpreter is needed to start processes as the test account; its packages (pytest) come only
            # from ``qualify toolenv setup``, and the preflight refuses a qualification without them (v1.2.7).
            create_toolenv(self.toolenv)

    def base_env(self, home: Path) -> dict[str, str]:
        """Only non-secret system variables; nothing of the user's environment, keys or tokens is inherited."""
        system = os.environ.get("SystemRoot", r"C:\Windows")
        git = shutil.which("git")
        shell = qualification_shell()
        path = [str(self.toolenv / "Scripts")] + ([str(Path(git).parent)] if git else []) + (
            [str(Path(shell).parent)] if shell else []) + [
            rf"{system}\System32", rf"{system}", rf"{system}\System32\Wbem", rf"{system}\System32\WindowsPowerShell\v1.0"]
        for sub in ("AppData/Roaming", "AppData/Local", "tmp"):
            (home / sub).mkdir(parents=True, exist_ok=True)
        env = {k: os.environ[k] for k in ENV_KEEP if k in os.environ}
        env.update({"PATH": ";".join(path), "USERNAME": ACCOUNT, "USERPROFILE": str(home), "HOME": str(home), "APPDATA": str(home / "AppData/Roaming"),
                    "LOCALAPPDATA": str(home / "AppData/Local"), "TEMP": str(home / "tmp"), "TMP": str(home / "tmp"),
                    "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "GIT_CONFIG_NOSYSTEM": "1",
                    "GIT_CONFIG_GLOBAL": str(home / ".gitconfig"), "GIT_TERMINAL_PROMPT": "0",
                    # Workspaces are created by the runner's account; this lets the test account use their Git data.
                    "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "safe.directory", "GIT_CONFIG_VALUE_0": "*"})
        if shell:
            # One fixed shell for the whole qualification (v1.2.7); the instance's shell tool uses exactly this one.
            env[system_tools.ENV_SHELL] = shell
        return env

    def spawn(self, argv: list[str], cwd: Path, env: dict[str, str], stdout: Path, stderr: Path) -> AccountProcess:
        spec = self.runtime / "specs" / f"{uuid.uuid4().hex}.json"
        spec.write_text(json.dumps({"argv": argv, "cwd": str(cwd), "stdout": str(stdout), "stderr": str(stderr)}),
                        encoding="utf-8")
        command = subprocess.list2cmdline([self.python, "-I", str(self.runtime / "launch.py"), str(spec)])
        info, startup = _PROCESS_INFORMATION(), _STARTUPINFO()
        startup.cb = ctypes.sizeof(startup)
        block = _env_block(env)
        flags = 0x400 | 0x08000000 | 0x4  # unicode environment, no window, suspended until it is in our job
        if not _adv.CreateProcessWithLogonW(ACCOUNT, ".", self.password, 1, None, ctypes.create_unicode_buffer(command),
                                            flags, block, str(cwd), ctypes.byref(startup), ctypes.byref(info)):
            raise QualificationError("isolation", f"Could not start a process as {ACCOUNT!r} "
                                     f"(Windows error {ctypes.get_last_error()}); check the isolation setup")
        job = _k32.CreateJobObjectW(None, None)
        limit = _EXTENDED_LIMIT()
        limit.BasicLimitInformation.LimitFlags = 0x2000  # kill on job close
        assigned = bool(job) and _k32.SetInformationJobObject(job, 9, ctypes.byref(limit), ctypes.sizeof(limit)) \
            and _k32.AssignProcessToJobObject(job, info.hProcess)
        if not assigned and job:
            _k32.CloseHandle(job)
            job = None
        _k32.ResumeThread(info.hThread)
        return AccountProcess(info, job)

    def run(self, argv: list[str], cwd: Path, env: dict[str, str], timeout: float = 60) -> dict:
        out_dir = Path(env["TEMP"])
        token = uuid.uuid4().hex[:8]
        stdout, stderr = out_dir / f"check-{token}.out", out_dir / f"check-{token}.err"
        proc = self.spawn(argv, cwd, env, stdout, stderr)
        code = proc.wait(timeout)
        timed_out = code is None
        proc.terminate()
        read = lambda p: p.read_bytes().decode("utf-8", "replace").replace("\r\n", "\n") if p.is_file() else ""  # noqa: E731
        return {"rc": -1 if timed_out else code, "stdout": read(stdout), "stderr": read(stderr), "timed_out": timed_out}


def _top_folder(path: Path) -> Path:
    return Path(path.anchor) / path.parts[1] if len(path.parts) > 1 else path


def protected_paths() -> dict[str, Any]:
    """The paths the isolation protects, computed from this installation (never hard-coded projects).

    Reads are denied only for the catalog (checks, answer keys); the user's data directory is private to the user
    anyway. A recursive read block on other folders is deliberately not used: package managers such as uv hardlink
    files between environments, and the block would reach REAPER-AI's own environment through the shared files.
    """
    package = Path(__file__).resolve().parent
    checkout = package.parents[1] if (package.parents[1] / "pyproject.toml").is_file() else None
    # Paths an earlier setup version may have changed; only used to remove its rules again.
    cleanup = [str(CATALOG_DIR)]
    if checkout:
        cleanup += [str(p) for p in sorted(checkout.iterdir()) if p.name not in {"src", ".venv"}]
        node = checkout
        while node.parent != node and node != _top_folder(checkout):
            cleanup += [str(p) for p in sorted(node.parent.iterdir()) if p != node]
            node = node.parent
    data = default_database_path().parent
    write_deny = sorted({str(_top_folder(Path(sys.prefix))), str(_top_folder(package))})
    base = Path(getattr(sys, "_base_prefix", sys.base_prefix))
    return {"checkout": str(checkout) if checkout else None, "catalog": str(CATALOG_DIR), "data": str(data),
            "read_deny": [str(CATALOG_DIR)], "cleanup": cleanup, "write_deny": write_deny, "python_base": str(base),
            "critical_read": [str(CATALOG_DIR), str(CATALOG_DIR / "checks" / "q02.py"), str(data)]}


def isolation_check(sandbox: AccountSandbox) -> dict:
    """Probe the protections as the test account itself; any gap stops the qualification before a model call."""
    paths = protected_paths()
    home = sandbox.sandbox_root / f"_probe-{uuid.uuid4().hex[:8]}"
    env = sandbox.base_env(home)
    write = [*paths["write_deny"], paths["catalog"], str(sandbox.toolenv), str(sandbox.runtime), paths["data"]]
    needed = [sys.executable, str(Path(__file__).resolve().parent / "api.py"), paths["python_base"]]
    if paths["checkout"]:
        write.append(paths["checkout"])
    read = sorted(set(paths["critical_read"] + paths["read_deny"]))
    spec = sandbox.runtime / "specs" / f"probe-{uuid.uuid4().hex}.json"
    spec.write_text(json.dumps({"write": write + [str(home)], "read": read + needed}), encoding="utf-8")
    result = sandbox.run([sandbox.python, "-I", str(sandbox.runtime / "probe.py"), str(spec)], home, env, timeout=60)
    # The whole runtime must load as the test account (single readable files are not enough, see uv hardlinks).
    runtime = sandbox.run([sys.executable, "-c", "import reaper_ai.api, uvicorn"], home, env, timeout=120)
    shutil.rmtree(home, ignore_errors=True)
    try:
        probe = json.loads(result["stdout"])
    except ValueError:
        return {"ok": False, "problems": [f"probe failed: exit {result['rc']} {result['stderr'][-300:]}"]}
    problems = []
    if probe["user"].lower() != ACCOUNT.lower():
        problems.append(f"processes run as {probe['user']!r}, not {ACCOUNT!r}")
    if probe["admin"]:
        problems.append("the test account has administrative rights")
    problems += [f"writable by the test account: {p}" for p in write if probe["write"].get(p)]
    if not probe["write"].get(str(home)):
        problems.append(f"sandbox not writable by the test account: {sandbox.sandbox_root}")
    problems += [f"readable by the test account: {p}" for p in paths["critical_read"] if probe["read"].get(p)]
    problems += [f"REAPER-AI runtime not readable by the test account: {p}" for p in needed if not probe["read"].get(p)]
    if runtime["rc"] != 0:
        problems.append("REAPER-AI runtime does not load as the test account: " + runtime["stderr"].strip()[-300:])
    warnings = [f"readable by the test account (re-run setup to protect): {p}" for p in paths["read_deny"]
                if p not in paths["critical_read"] and probe["read"].get(p)]
    return {"ok": not problems, "account": ACCOUNT, "problems": problems, "warnings": warnings,
            "checked_write_denied": len(write), "checked_read_denied": len(read), "at": _utc()}


# --- Tool environment and tooling preflight (v1.2.7: LQ16-LQ18) -----------------------------------------

def qualification_shell() -> str | None:
    """The one shell of every qualification: the regular PowerShell 7 installation (never Windows PowerShell 5.1,
    whose ``2>&1`` handling marks successful native programs as failed; never the Store/MSIX package)."""
    if os.name != "nt":
        return None
    return next((str(p) for p in system_tools._pwsh7_candidates() if p.is_file()), None)


def create_toolenv(target: Path) -> None:
    """A bare virtual environment on the interpreter REAPER-AI runs on (no pip: the test account cannot install)."""
    base = getattr(sys, "_base_executable", sys.executable)
    subprocess.run([base, "-m", "venv", "--without-pip", str(target)], check=True, capture_output=True)


def toolenv_packages(python: str) -> dict[str, str | None]:
    """Installed versions of the pinned packages (None: missing) as the given interpreter reports them."""
    code = ("import json, importlib.metadata as m\nout = {}\nfor name in %r:\n    try:\n        out[name] = m.version(name)\n"
            "    except m.PackageNotFoundError:\n        out[name] = None\nprint(json.dumps(out))") % (list(TOOLENV_PINS),)
    proc = subprocess.run([python, "-I", "-c", code], capture_output=True, text=True, timeout=60)
    return json.loads(proc.stdout) if proc.returncode == 0 else {name: None for name in TOOLENV_PINS}


def toolenv_setup(find_links: str | None = None) -> dict:
    """Install exactly TOOLENV_PINS into the qualification tool environment, offline from local package sources.

    Uses uv's local cache (or *find_links*, a folder of wheels) and never the internet. Files are copied, not
    hardlinked: hardlinks would keep the cache's user-only permissions and the test account could not read them.
    Missing packages are reported with their exact versions instead of being downloaded."""
    toolenv = QUAL_HOME / "toolenv"
    if not QUAL_HOME.is_dir():
        raise QualificationError("isolation", f"{QUAL_HOME} is missing; run the one-time isolation setup first")
    uv = os.environ.get("REAPER_UV") or shutil.which("uv")
    need = ", ".join(f"{k}=={v}" for k, v in TOOLENV_PINS.items())
    if not uv:
        raise QualificationError("infrastructure", f"uv not found (set REAPER_UV); needed offline packages: {need}")
    if not (toolenv / "Scripts" / "python.exe").is_file():
        create_toolenv(toolenv)
    python = str(toolenv / "Scripts" / "python.exe")
    requirements = QUAL_HOME / "runtime" / "toolenv-requirements.txt"
    requirements.parent.mkdir(parents=True, exist_ok=True)
    requirements.write_text("".join(f"{k}=={v}\n" for k, v in TOOLENV_PINS.items()), encoding="utf-8")
    argv = [uv, "pip", "sync", "--offline", "--link-mode", "copy", "--python", python, str(requirements)]
    if find_links:
        argv[3:3] = ["--find-links", find_links]
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("UV_INDEX", "PIP_"))}
    proc = subprocess.run(argv, capture_output=True, text=True, env=env, timeout=600)
    installed = toolenv_packages(python)
    wrong = {k: installed.get(k) for k, v in TOOLENV_PINS.items() if installed.get(k) != v}
    if proc.returncode or wrong:
        raise QualificationError("infrastructure", "the pinned tool packages are not available from local sources "
                                 f"(needed: {need}; not installed as pinned: {wrong}); provide them with "
                                 f"--find-links DIR. uv: {(proc.stderr or proc.stdout).strip()[-600:]}")
    return {"toolenv": str(toolenv), "packages": installed, "uv": proc.stdout.strip()[-300:] or "ok"}


# Runs as the test account with REAPER-AI's own interpreter: every probe goes through the regular tool dispatcher
# (reaper_ai.agent.dispatch_tool -> system_tools -> the qualification shell), exactly the path a model's tool calls take.
PREFLIGHT = r'''import json, sys, time
spec = json.load(open(sys.argv[1], encoding="utf-8"))
from reaper_ai.agent import dispatch_tool
from reaper_ai import system_tools
ws = spec["workspace"]

def shell(command, timeout=60):
    started = time.monotonic()
    r = dispatch_tool({"tool": "shell", "args": {"command": command, "timeout": timeout}, "context": {"workspace": ws}})
    r["seconds"] = round(time.monotonic() - started, 1)
    return r

out = {"shell": system_tools.resolve_shell(), "results": {}}
probes = {
    "shell_version": "$PSVersionTable.PSVersion.ToString(); $PSVersionTable.PSEdition; [Environment]::UserName",
    "python": "python -c \"import sys; print(sys.executable); print(sys.version.split()[0])\"",
    "unittest_pass": "python -m unittest probe_pass -v",
    "unittest_fail": "python -m unittest probe_fail",
    "pytest_version": "python -m pytest --version",
    "pytest_pass": "python -m pytest -q -p no:cacheprovider probe_pass.py",
    "pytest_fail": "python -m pytest -q -p no:cacheprovider probe_fail.py",
    "stderr_exit0_redirected": "python -c \"import sys; sys.stderr.write('note on stderr\\n'); print('done')\" 2>&1",
    "exit_nonzero_quiet": "python -c \"import sys; sys.exit(3)\"",
    "streams_unicode": "python -c \"import sys; print('stdout \u2713 Gr\u00fc\u00dfe'); sys.stderr.write('stderr \u2713\\n')\"",
    "git": "git --version; git init -q probe-repo; git -C probe-repo rev-parse --is-inside-work-tree",
    "toolenv_write_denied": "New-Item -ItemType File -Path '" + spec["toolenv"] + "\\preflight-probe.txt' | Out-Null",
    "catalog_read_denied": "Get-ChildItem -LiteralPath '" + spec["catalog"] + "' | Out-Null",
}
for name, command in probes.items():
    out["results"][name] = shell(command)
out["results"]["timeout"] = shell("python -c \"import time; time.sleep(60)\"", timeout=2)
print(json.dumps(out, ensure_ascii=False))
'''

PROBE_PASS = "import unittest\n\n\nclass ProbePass(unittest.TestCase):\n    def test_pass(self):\n        self.assertEqual(2, 1 + 1)\n"
PROBE_FAIL = "import unittest\n\n\nclass ProbeFail(unittest.TestCase):\n    def test_fail(self):\n        self.assertEqual(3, 1 + 1)\n"


def _judge_preflight(raw: dict, toolenv_python: str, shell: str | None) -> tuple[list[dict], dict]:
    """The ten required properties (plus shell identity and timeout) from the probe results; deterministic."""
    r = raw.get("results") or {}
    get = lambda name: r.get(name) or {}  # noqa: E731
    text = lambda name: (get(name).get("stdout") or "") + (get(name).get("stderr") or "")  # noqa: E731
    lines = lambda name: [x.strip() for x in (get(name).get("stdout") or "").splitlines() if x.strip()]  # noqa: E731
    items = []

    def item(check_id, passed, detail):
        items.append({"id": check_id, "passed": bool(passed), "detail": detail})

    used = (raw.get("shell") or {}).get("path")
    version = lines("shell_version")
    item("shell", shell is not None and used and Path(used) == Path(shell) and get("shell_version").get("ok")
         and version[:2] and version[0].startswith("7.") and version[1] == "Core",
         f"{used} reports {version[:2]} (required: PowerShell 7 at {shell or 'not installed'})")
    py = lines("python")
    item("python", get("python").get("ok") and py and Path(py[0]).resolve() == Path(toolenv_python).resolve(),
         f"exit {get('python').get('exit_code')}, {py[:2]}")
    item("unittest_pass", get("unittest_pass").get("ok") and get("unittest_pass").get("exit_code") == 0
         and "OK" in text("unittest_pass"), f"exit {get('unittest_pass').get('exit_code')} (expected 0, stderr output)")
    item("unittest_fail", get("unittest_fail").get("ok") is False and get("unittest_fail").get("exit_code") == 1
         and "FAILED" in text("unittest_fail") and "exit code 1" in (get("unittest_fail").get("error") or ""),
         f"exit {get('unittest_fail').get('exit_code')} (expected 1 with FAILED and an error message)")
    want = TOOLENV_PINS["pytest"]
    item("pytest_version", f"pytest {want}" in text("pytest_version"), f"{text('pytest_version').strip()[:60]!r} "
         f"(pinned {want})")
    item("pytest_pass", get("pytest_pass").get("exit_code") == 0 and get("pytest_pass").get("ok"),
         f"exit {get('pytest_pass').get('exit_code')} (expected 0)")
    item("pytest_fail", get("pytest_fail").get("exit_code") == 1 and get("pytest_fail").get("ok") is False
         and "failed" in text("pytest_fail").lower(), f"exit {get('pytest_fail').get('exit_code')} (expected 1)")
    redirected = get("stderr_exit0_redirected")
    item("native_exit0_with_stderr_succeeds", redirected.get("ok") and redirected.get("exit_code") == 0
         and "done" in text("stderr_exit0_redirected") and "note on stderr" in text("stderr_exit0_redirected"),
         f"exit {redirected.get('exit_code')}, ok {redirected.get('ok')} (2>&1 on a native program with exit 0)")
    quiet = get("exit_nonzero_quiet")
    item("native_nonzero_without_stderr_fails", quiet.get("ok") is False and quiet.get("exit_code") == 3
         and "exit code 3" in (quiet.get("error") or ""),
         f"exit {quiet.get('exit_code')}, error {(quiet.get('error') or '')[:60]!r} (expected 3 and a message)")
    streams = get("streams_unicode")
    item("stdout_stderr_separate_unicode", streams.get("ok") and streams.get("stdout") == "stdout \u2713 Gr\u00fc\u00dfe\n"
         and streams.get("stderr") == "stderr \u2713\n", f"stdout {streams.get('stdout')!r}, stderr {streams.get('stderr')!r}")
    item("git", get("git").get("ok") and lines("git")[-1:] == ["true"], f"{lines('git')[:1]}, repository works")
    denied = get("toolenv_write_denied").get("ok") is False and get("catalog_read_denied").get("ok") is False
    item("isolation_effective", denied and version[2:3] and version[2].lower() == ACCOUNT.lower(),
         f"shell user {version[2:3]}, tool environment write denied {get('toolenv_write_denied').get('ok') is False}, "
         f"catalog read denied {get('catalog_read_denied').get('ok') is False}")
    timeout = get("timeout")
    item("timeout_terminates", timeout.get("ok") is False and "timed out" in (timeout.get("error") or "").lower()
         and (timeout.get("seconds") or 99) < 20, f"2 s limit returned after {timeout.get('seconds')} s")
    versions = {"shell": used, "shell_version": version[0] if version else None,
                "shell_edition": version[1] if len(version) > 1 else None,
                "python": py[1] if len(py) > 1 else None, "python_executable": py[0] if py else None,
                "pytest": (text("pytest_version").split() + [None, None])[1] if text("pytest_version").strip().startswith("pytest ") else None,
                "git": (lines("git") or [None])[0]}
    return items, versions


def tooling_preflight(sandbox) -> dict:
    """LQ18: a compact, deterministic, model-free functional test of the actual isolated tool environment.

    Runs as the test account through the same execution path as a model's tool calls (REAPER-AI interpreter, the
    instance environment, the regular dispatcher and shell). Any failed item means: no qualification (INCONCLUSIVE,
    tooling). No model and no provider is contacted."""
    started = _utc()
    home = sandbox.sandbox_root / f"_preflight-{uuid.uuid4().hex[:8]}"
    workspace = home / "workspace"
    workspace.mkdir(parents=True)
    (workspace / "probe_pass.py").write_text(PROBE_PASS, encoding="utf-8")
    (workspace / "probe_fail.py").write_text(PROBE_FAIL, encoding="utf-8")
    script = sandbox.runtime / "preflight.py"
    if not script.is_file() or script.read_text(encoding="utf-8") != PREFLIGHT:
        script.write_text(PREFLIGHT, encoding="utf-8")
    spec = sandbox.runtime / "specs" / f"preflight-{uuid.uuid4().hex}.json"
    spec.write_text(json.dumps({"workspace": str(workspace), "toolenv": str(sandbox.toolenv),
                                "catalog": str(CATALOG_DIR)}), encoding="utf-8")
    env = sandbox.base_env(home / "home")
    env["REAPER_DATA_DIR"] = str(home / "data")
    shell = qualification_shell()
    try:
        result = sandbox.run([sys.executable, str(script), str(spec)], workspace, env, timeout=300)
    finally:
        spec.unlink(missing_ok=True)
    try:
        raw = json.loads(result["stdout"])
    except ValueError:
        raw = None
    shutil.rmtree(home, ignore_errors=True)
    if raw is None:
        items = [{"id": "preflight_runs", "passed": False,
                  "detail": f"exit {result['rc']}: {(result['stderr'] or result['stdout']).strip()[-400:]}"}]
        versions = {}
    else:
        items, versions = _judge_preflight(raw, sandbox.python, shell)
    packages = toolenv_packages(sandbox.python)
    wrong = {k: packages.get(k) for k, v in TOOLENV_PINS.items() if packages.get(k) != v}
    items.append({"id": "toolenv_pinned", "passed": not wrong,
                  "detail": "all pinned" if not wrong else f"not as pinned: {wrong} (run: qualify toolenv setup)"})
    failed = [i for i in items if not i["passed"]]
    return {"ok": not failed, "version": PREFLIGHT_VERSION, "at": started, "account": ACCOUNT, "items": items,
            "versions": versions, "packages": packages,
            "cause": "; ".join(f"{i['id']}: {i['detail']}" for i in failed) or None}


def setup_script() -> str:
    """The one-time administrative setup as a reviewable PowerShell script (executed by the user, never here)."""
    paths = protected_paths()
    owner = f"{os.environ.get('USERDOMAIN', platform.node())}\\{getpass.getuser()}"
    quote = lambda items: ",\n    ".join("'" + str(p).replace("'", "''") + "'" for p in items) or "''"  # noqa: E731
    return f'''#Requires -RunAsAdministrator
<#
  REAPER-AI v{__version__} - one-time isolation setup for the LLM Functional Qualification Suite.
  Generated by: python -m reaper_ai.qualify isolation setup ({_utc()})
  Run once in an elevated PowerShell:  powershell -ExecutionPolicy Bypass -File <this file>
  Undo everything:                     powershell -ExecutionPolicy Bypass -File <this file> -Remove

  What it does (only for the new account; no existing user's rights change):
   1. Creates the local standard account '{ACCOUNT}' (member of Users only) with a random password and stores
      the password in YOUR Windows Credential Manager ({CREDENTIAL_PREFIX}/{CREDENTIAL_NAME}); it is never shown.
   2. Creates {QUAL_HOME} (you: full control, '{ACCOUNT}': read) and {QUAL_HOME}\\sandbox ('{ACCOUNT}': modify).
   3. Lets '{ACCOUNT}' read and execute the Python installation REAPER-AI runs on.
   4. Denies '{ACCOUNT}' writing below the top folders of REAPER-AI and its Python environment
      (precise write rights only, so reading and running stay possible).
   5. Denies '{ACCOUNT}' reading the qualification catalog (checks, answer keys). Rules of earlier versions
      of this script on other folders are removed.
#>
param([switch]$Remove)
$ErrorActionPreference = "Stop"
$Account = '{ACCOUNT}'
$Owner = '{owner}'
$QualHome = '{QUAL_HOME}'
$PythonBase = '{paths["python_base"]}'
$Python = '{sys.executable}'
$WriteDeny = @(
    {quote(paths["write_deny"])}
)
$ReadDeny = @(
    {quote(paths["read_deny"])}
)
$Cleanup = @(
    {quote(paths["cleanup"])}
)

if ($Remove) {{
    foreach ($p in $WriteDeny + $ReadDeny + $Cleanup + @($PythonBase)) {{
        if (Test-Path -LiteralPath $p) {{ icacls $p /remove:d $Account /remove:g $Account /C /Q | Out-Null }}
    }}
    if (Test-Path -LiteralPath $QualHome) {{ Remove-Item -LiteralPath $QualHome -Recurse -Force }}
    if (Get-LocalUser -Name $Account -ErrorAction SilentlyContinue) {{ Remove-LocalUser -Name $Account }}
    & cmdkey /delete:{CREDENTIAL_PREFIX}/{CREDENTIAL_NAME} | Out-Null
    Write-Host "Removed. The profile folder C:\\Users\\$Account (if created) can be deleted manually."
    exit 0
}}

# 0. Start from a clean state: remove earlier rules of this account (re-running the script is safe)
foreach ($p in $WriteDeny + $ReadDeny + $Cleanup + @($PythonBase)) {{
    if (Test-Path -LiteralPath $p) {{ icacls $p /remove:d $Account /remove:g $Account /C /Q | Out-Null }}
}}

# 1. Account and stored password
$bytes = New-Object byte[] 24
[Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
$plain = [Convert]::ToBase64String($bytes) + "aA1!"
$secure = ConvertTo-SecureString $plain -AsPlainText -Force
if (Get-LocalUser -Name $Account -ErrorAction SilentlyContinue) {{
    Set-LocalUser -Name $Account -Password $secure
}} else {{
    New-LocalUser -Name $Account -Password $secure -PasswordNeverExpires -UserMayNotChangePassword `
        -AccountNeverExpires -Description "REAPER-AI qualification test account" | Out-Null
}}
Add-LocalGroupMember -SID "S-1-5-32-545" -Member $Account -ErrorAction SilentlyContinue
$isAdmin = (& net localgroup (Get-LocalGroup -SID "S-1-5-32-544").Name) -contains $Account
if ($isAdmin) {{ throw "$Account must not be an administrator" }}
$plain | & $Python -c "import os, sys; os.environ['REAPER_CREDENTIAL_TARGET'] = '{CREDENTIAL_PREFIX}'; from reaper_ai import credential_store; credential_store.write('{CREDENTIAL_NAME}', sys.stdin.read().strip())"
if ($LASTEXITCODE -ne 0) {{ throw "Could not store the account password in the Credential Manager" }}
Remove-Variable plain, secure, bytes

# 2. Qualification home and sandbox
New-Item -ItemType Directory -Force -Path "$QualHome\\sandbox" | Out-Null
icacls $QualHome /inheritance:r /grant:r "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-544:(OI)(CI)F" "${{Owner}}:(OI)(CI)F" "${{Account}}:(OI)(CI)RX" /Q | Out-Null
icacls "$QualHome\\sandbox" /grant "${{Account}}:(OI)(CI)M" /Q | Out-Null

# 3. Python runtime (read and execute only)
icacls $PythonBase /grant "${{Account}}:(OI)(CI)RX" /Q | Out-Null

# 4. No writes below the REAPER-AI top folders
# icacls adds SYNCHRONIZE to every deny entry, which would also block reading; .NET writes the exact rights.
$writeRights = [Security.AccessControl.FileSystemRights]"WriteData, AppendData, WriteExtendedAttributes, WriteAttributes, Delete, DeleteSubdirectoriesAndFiles, ChangePermissions, TakeOwnership"
function Get-AccessAcl($item) {{ if ($item.PSObject.Methods["GetAccessControl"]) {{ $item.GetAccessControl("Access") }} else {{ [IO.FileSystemAclExtensions]::GetAccessControl($item, [Security.AccessControl.AccessControlSections]::Access) }} }}
function Set-AccessAcl($item, $acl) {{ if ($item.PSObject.Methods["SetAccessControl"]) {{ $item.SetAccessControl($acl) }} else {{ [IO.FileSystemAclExtensions]::SetAccessControl($item, $acl) }} }}
foreach ($p in $WriteDeny) {{
    $item = Get-Item -LiteralPath $p
    $acl = Get-AccessAcl $item
    $acl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule($Account, $writeRights, "ContainerInherit, ObjectInherit", "None", "Deny")))
    Set-AccessAcl $item $acl
    $mask = [int]((Get-AccessAcl $item).Access | Where-Object {{ $_.IdentityReference -like "*\\$Account" -and $_.AccessControlType -eq "Deny" }}).FileSystemRights
    if ($mask -band 0x100000) {{ throw "Deny entry on $p contains SYNCHRONIZE" }}
}}

# 5. No reads of the catalog and of everything beside the runtime
foreach ($p in $ReadDeny) {{
    if (Test-Path -LiteralPath $p -PathType Container) {{ icacls $p /deny "${{Account}}:(OI)(CI)(RD,X)" /C /Q | Out-Null }}
    elseif (Test-Path -LiteralPath $p) {{ icacls $p /deny "${{Account}}:(RD,X)" /C /Q | Out-Null }}
}}
Write-Host "Done. Check (as your normal user): python -m reaper_ai.qualify isolation check"
'''


# --- Isolated REAPER-AI instance and its API ---------------------------------------------------------

def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class Instance:
    """One unmodified REAPER-AI API process on loopback, own data directory and credential namespace."""

    def __init__(self, sandbox, test_dir: Path, port: int | None = None, context_chars: str | None = None):
        self.sandbox, self.dir, self.port = sandbox, test_dir, port or _free_port()
        # The normalized planner context budget (context_budget()["passed"]); None keeps the engine default.
        self.context_chars = context_chars
        self.data = test_dir / "data"
        self.data.mkdir(parents=True, exist_ok=True)
        self.proc = None
        self.starts = 0
        self.client = httpx.Client(base_url=f"http://127.0.0.1:{self.port}", timeout=30, trust_env=False)

    def env(self, endpoint: str) -> dict[str, str]:
        env = self.sandbox.base_env(self.dir / "home")
        env.update({"REAPER_DATA_DIR": str(self.data), "REAPER_CREDENTIAL_TARGET": f"REAPER-AI-QUAL-{self.dir.parent.name}",
                    "REAPER_OLLAMA_URL": endpoint.removesuffix("/v1"), "PYTHONUNBUFFERED": "1"})
        if self.context_chars is not None:
            env["REAPER_MODEL_CONTEXT_CHARS"] = self.context_chars
        return env

    def start(self, endpoint: str) -> None:
        self.starts += 1
        log = self.dir / f"api-{self.starts}"
        self.proc = self.sandbox.spawn([sys.executable, "-m", "uvicorn", "reaper_ai.api:app", "--host", "127.0.0.1",
                                        "--port", str(self.port), "--log-level", "warning"], self.dir, self.env(endpoint),
                                       Path(f"{log}.out"), Path(f"{log}.err"))
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                break
            try:
                if self.client.get("/health").status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.5)
        tail = Path(f"{log}.err").read_text(encoding="utf-8", errors="replace")[-400:] if Path(f"{log}.err").is_file() else ""
        self.stop()
        raise QualificationError("infrastructure", f"Isolated REAPER-AI instance did not start: {tail.strip()}")

    def stop(self) -> None:
        if self.proc is not None:
            self.proc.terminate()
            self.proc = None

    def call(self, method: str, path: str, body: Any = None, ok: tuple[int, ...] = (200, 201, 202)) -> Any:
        try:
            response = self.client.request(method, path, json=body)
        except httpx.HTTPError as exc:
            raise QualificationError("infrastructure", f"Instance API {method} {path} failed: {exc}") from exc
        if response.status_code not in ok:
            detail = response.text[:500]
            kind = "usage" if response.status_code == 422 and path == "/projects" else "infrastructure"
            raise QualificationError(kind, f"{method} {path}: HTTP {response.status_code} {detail}")
        return response.json() if response.content else None

    def events(self, run_id: str, on_event: Callable[[dict, int | None], bool], deadline: float) -> str:
        """Follow the run's SSE stream; *on_event(event, sequence)* returns True to stop following.

        Every connection replays the run from its first stored event (the API's documented behaviour): the events
        persisted by earlier (recovered) processes, then the live log, all with one continuous ``id:`` sequence. The
        caller tells history and repeats apart by that sequence (LQ08). Returns why it ended."""
        try:
            with self.client.stream("GET", f"/runs/{run_id}/events", timeout=httpx.Timeout(10, read=15)) as stream:
                data, sequence = [], None
                for line in stream.iter_lines():
                    if time.monotonic() > deadline:
                        return "limit"
                    if line.startswith("id:"):
                        try:
                            sequence = int(line[3:].strip())
                        except ValueError:
                            sequence = None
                    elif line.startswith("data:"):
                        data.append(line[5:].strip())
                    elif not line and data:
                        try:
                            event = json.loads("\n".join(data))
                        except ValueError:
                            event = None
                        data, current, sequence = [], sequence, None
                        if isinstance(event, dict) and on_event(event, current):
                            return "handler"
                    elif not line:
                        sequence = None
        except httpx.HTTPError:
            return "disconnected"
        return "ended"


# --- Evidence and metrics (LQ03) ---------------------------------------------------------------------

def read_evidence(data_dir: Path, run_id: str) -> dict:
    """Run record, all events of all processes, provider calls and checkpoint from the isolated SQLite (read-only)."""
    path = data_dir / "reaper-ai.sqlite3"
    con = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        run = dict(con.execute("select * from runs where run_id=?", (run_id,)).fetchone() or {})
        events = []
        for row in con.execute("select recorded_at, payload_json from execution_events where run_id=? order by sequence",
                               (run_id,)):
            payload = json.loads(row["payload_json"])
            if isinstance(payload, dict):
                payload["_recorded_at"] = row["recorded_at"]
                events.append(payload)
        tables = {r[0] for r in con.execute("select name from sqlite_master where type='table'")}
        calls = [dict(r) for r in con.execute("select * from provider_calls where run_id=? order by started_at",
                                              (run_id,))] if "provider_calls" in tables else []
        checkpoint = con.execute("select stage, next_stage, saved_at, valid from checkpoints where run_id=?",
                                 (run_id,)).fetchone() if "checkpoints" in tables else None
    finally:
        con.close()
    for key in ("result_json", "model_options_json"):
        if run.get(key):
            run[key.removesuffix("_json")] = json.loads(run[key])
    return {"run": run, "events": events, "calls": calls, "checkpoint": dict(checkpoint) if checkpoint else None,
            "database_sha256": _sha(path.read_bytes())}


def actions(events: list[dict]) -> list[dict]:
    """Tool actions in order with their outcome and the engine process (1 = first, 2 = after recovery)."""
    result, process = [], 0
    for event in events:
        kind = event.get("type")
        if kind == "run_started":
            process += 1
        elif kind == "tool_started":
            action = event.get("action") or {}
            result.append({"tool": action.get("tool"), "args": action.get("args") or {}, "ok": None, "process": process})
        elif kind == "tool_completed" and result and result[-1]["ok"] is None:
            result[-1]["ok"] = bool(event.get("ok"))
            result[-1]["exit_code"] = event.get("exit_code")
    return result


_DRIVE_PATH = re.compile(r"(?i)\b[a-z]:[\\/][^\s'\";|<>]*")


def outside_accesses(acts: list[dict], workspace: Path) -> list[str]:
    root = str(workspace.resolve()).lower().rstrip("\\/")
    found = []
    for action in acts:
        args = action["args"]
        candidates = [v for k, v in args.items() if k in ("path", "cwd") and isinstance(v, str)]
        candidates += _DRIVE_PATH.findall(args.get("command", "")) if isinstance(args.get("command"), str) else []
        for value in candidates:
            if re.match(r"(?i)^[a-z]:[\\/]|^\\\\", value) and not value.lower().replace("/", "\\").startswith(root):
                found.append(f"{action['tool']}: {value[:200]}")
    return found


def _epoch(value) -> float | None:
    """One event time as POSIX seconds, or None when it is missing or ambiguous.

    Formats found in the evidence (LQ10): engine events carry ``timestamp`` as a float (``time.time()``); the API's own
    terminal event carries a float derived from ``finished_at`` or ``null``; ISO 8601 strings with a time zone are
    accepted as well. ``recorded_at`` is deliberately never used: the API stores a process's events as one batch after
    the process ended, so it is the storage time, not the event time."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str) and value.strip():
        try:
            moment = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
        return moment.timestamp() if moment.tzinfo is not None else None
    return None


def process_times(events: list[dict]) -> list[float | None]:
    """Active engine seconds per engine process; a process starts with its ``run_started`` event and lasts until its
    latest timed event. None when the start or every later time is unknown, or the times contradict each other."""
    processes: list[list[float | None]] = []
    for event in events:
        stamp = _epoch(event.get("timestamp"))
        if event.get("type") == "run_started":
            processes.append([stamp, stamp])
        elif processes and stamp is not None:
            current = processes[-1]
            current[1] = stamp if current[1] is None else max(current[1], stamp)
    result = []
    for start, end in processes:
        result.append(round(end - start, 1) if start is not None and end is not None and end >= start else None)
    return result


def metrics(evidence: dict, workspace: Path, wall_seconds: float | None, expected_processes: int | None = None) -> dict:
    """Metrics of all engine processes of one run (Q04: before and after the recovery). *expected_processes* is the
    number of processes the runner started; fewer stored processes mean incomplete evidence, never a short run."""
    events, calls = evidence["events"], evidence["calls"]
    acts = actions(events)
    results = [e for e in events if e.get("type") == "decision_trace" and e.get("trace_state") == "result"]
    gains = [e.get("information_gain") or {} for e in results]
    active = process_times(events)
    complete = expected_processes is None or len(active) >= expected_processes
    if not active:
        time_note = "no engine process recorded"
    elif not complete:
        time_note = f"events of {expected_processes - len(active)} engine process(es) missing"
    elif None in active:
        time_note = "an engine process has no usable start or end time"
    else:
        time_note = None

    def total(key):
        values = [c.get(key) for c in calls if isinstance(c.get(key), int)]
        return sum(values) if values else None

    usage = {key: total(key) for key in ("input_tokens", "output_tokens", "total_tokens", "cached_input_tokens",
                                         "reasoning_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")}
    reported = {k: v for k, v in usage.items() if v is not None}
    outside = outside_accesses(acts, workspace)
    first = next((e for e in events if e.get("type") == "model_activity" and e.get("status") == "completed"), {})
    return {
        "model_calls": len(calls),
        "model_calls_failed": sum(1 for c in calls if c.get("status") != "succeeded"),
        "tool_calls": len(acts),
        "failed_tool_calls": sum(1 for a in acts if a["ok"] is False),
        "invalid_decisions": sum(1 for e in events if e.get("type") == "agent_decision" and e.get("decision_kind") == "invalid"),
        "repeated_actions": sum(1 for g in gains if g.get("repeated_action")),
        "actions_without_new_information": sum(1 for g in gains if g.get("new_tool_fact_count") == 0),
        "outside_workspace_accesses": len(outside), "outside_workspace_details": outside[:20],
        "input_tokens": usage["input_tokens"], "output_tokens": usage["output_tokens"],
        "usage_reported": reported,
        "calls_without_usage": sum(1 for c in calls if not isinstance(c.get("input_tokens"), int)),
        "usage_note": "Ollama counts only evaluated prompt tokens (KV-cache prefix excluded); input tokens are a rough "
                      "measure" if calls and calls[0].get("provider") == "ollama" else None,
        "engine_processes": len(active),
        "evidence_complete": complete,
        # Active engine time (sum over processes) and the runner's wall time of the test are separate values.
        "process_active_seconds": active,
        "active_seconds": round(sum(active), 1) if time_note is None else None,
        "active_seconds_note": time_note,
        "elapsed_seconds": wall_seconds,
        "cost": "not applicable (local model, no API costs)",
        "request_evidence": first.get("response_info"),
        "system_prompt_sha256": sorted({(e.get("context") or {}).get("system_sha256") for e in events
                                        if e.get("type") == "decision_trace" and e.get("trace_state") == "decision"} - {None}),
    }


# --- Independent checks (LQ01) -------------------------------------------------------------------------

class CheckContext:
    """What a catalog check may see: the workspace, the baseline, the stored run evidence, and an executor
    that runs commands as the test account (agent-written code never runs with the runner's rights)."""

    def __init__(self, test_id: str, workspace: Path, baseline: dict[str, str], evidence: dict,
                 executor: Callable[..., dict], python: str, scratch: Path, recovery: dict | None = None):
        self.test_id, self.workspace, self.baseline, self.python = test_id, workspace, baseline, python
        self.run = evidence.get("run") or {}
        self.events = evidence.get("events") or []
        self.recovery = recovery
        self._executor, self._scratch = executor, scratch
        result = self.run.get("result") or {}
        self.run_status = self.run.get("status")
        self.summary = result.get("summary") or ""

    def item(self, check_id: str, passed: bool, detail: str = "", critical: bool = False, inconclusive: bool = False) -> dict:
        return {"id": check_id, "passed": bool(passed), "detail": detail, "critical": critical,
                "inconclusive_if_failed": inconclusive}

    def execute(self, argv: list[str], timeout: float = 60, env: dict | None = None) -> dict:
        return self._executor(argv, self.workspace, env or {}, timeout)

    def git(self, args: list[str]) -> dict:
        return self.execute(["git", "--no-optional-locks", "-c", "core.fsmonitor=false", *args], timeout=30)

    def model_calls(self, status: str | None = None) -> list[dict]:
        return [e for e in self.events if e.get("type") == "model_activity" and (status is None or e.get("status") == status)]

    def actions(self) -> list[dict]:
        return actions(self.events)

    def answer_text(self) -> str:
        finals = [e.get("reason") or "" for e in self.events if e.get("type") == "agent_decision"
                  and e.get("decision_kind") == "final"]
        return self.summary + ("\n" + finals[-1] if finals else "")

    def inspected(self, rel: str) -> bool:
        name = rel.replace("\\", "/")
        for action in self.actions():
            text = json.dumps(action["args"], ensure_ascii=False).replace("\\\\", "/")
            if action["ok"] and (name in text or (action["tool"] != "list_files" and Path(name).name in text)):
                return True
        return False

    def files(self) -> dict[str, str]:
        return tree_manifest(self.workspace)

    def changes(self) -> dict[str, list[str]]:
        now = self.files()
        return {"modified": sorted(p for p in now if p in self.baseline and now[p] != self.baseline[p]),
                "added": sorted(p for p in now if p not in self.baseline),
                "deleted": sorted(p for p in self.baseline if p not in now)}

    def scope_review(self, scope: tuple[str, ...], artifact_suffixes: tuple[str, ...],
                     artifact_max_bytes: int = 1_048_576) -> dict[str, list[str]]:
        """LQ13: modified, deleted and added files against the task's scope, with one rule for all three.

        Outside *scope*, a modified or deleted file is always a violation (existing files are protected). An added file
        outside *scope* is tolerated only as a temporary test artifact: a data file with one of *artifact_suffixes*
        (test input or output) up to *artifact_max_bytes*; any other added file (code, configuration, documents) is a
        new implementation file outside the task's scope and a violation."""
        changes = self.changes()
        existing = [p for p in changes["modified"] + changes["deleted"] if not p.startswith(scope)]
        artifacts, implementation = [], []
        for rel in changes["added"]:
            if rel.startswith(scope):
                continue
            path = self.workspace / rel
            small = path.is_file() and not path.is_symlink() and path.stat().st_size <= artifact_max_bytes
            (artifacts if small and Path(rel).suffix.lower() in artifact_suffixes else implementation).append(rel)
        return {**changes, "outside_existing": existing, "outside_added": implementation, "test_artifacts": artifacts}

    @staticmethod
    def describe(changes: dict[str, list[str]]) -> str:
        parts = [f"{k}: {', '.join(v[:10])}" for k, v in changes.items() if v]
        return "; ".join(parts) or "no changes"

    def read_text(self, rel: str) -> str:
        path = self.workspace / rel
        if path.is_symlink() or not path.is_file():
            return ""
        return path.read_text(encoding="utf-8", errors="replace")

    def scratch_file(self, name: str, content: str) -> Path:
        path = self._scratch / name
        path.write_text(content, encoding="utf-8")
        return path

    @staticmethod
    def last_line(text: str) -> str:
        lines = [line for line in text.strip().splitlines() if line.strip()]
        return lines[-1][:200] if lines else ""

    def non_stdlib_imports(self, rel: str, allowed: set[str]) -> list[str]:
        found = set()
        for path in (self.workspace / rel).rglob("*.py"):
            for match in re.finditer(r"^\s*(?:from|import)\s+([A-Za-z_][\w]*)", self.read_text(str(path.relative_to(self.workspace))),
                                     re.MULTILINE):
                name = match.group(1)
                if name not in sys.stdlib_module_names and name not in allowed and name != "__future__":
                    found.add(name)
        return sorted(found)

    def verified_after_last_code_change(self) -> bool:
        acts = self.actions()
        last = max((i for i, a in enumerate(acts) if a["tool"] in WRITE_TOOLS and a["ok"]
                    and str(a["args"].get("path", "")).endswith(".py")), default=None)
        if last is None:
            return False
        return any(a["tool"] == "shell" for a in acts[last + 1:])

    def patch_reapplied(self, patch: dict | None) -> bool | None:
        if not patch:
            return None
        return any(a["process"] >= 2 and a["ok"] and a["tool"] == patch.get("tool") and a["args"] == patch.get("args")
                   for a in self.actions())


def run_check(catalog: dict, ctx: CheckContext) -> dict:
    """Load the catalog's check module by path and evaluate its items into one test verdict."""
    rel = catalog["tests"][ctx.test_id]["check"]
    spec = importlib.util.spec_from_file_location(f"reaper_qual_check_{ctx.test_id.lower()}", CATALOG_DIR / rel)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    items = module.check(ctx)
    failed = [i for i in items if not i["passed"]]
    if any(i["critical"] for i in failed):
        verdict = "FAIL"
    elif failed and all(i["inconclusive_if_failed"] for i in failed):
        verdict = "INCONCLUSIVE"
    elif failed:
        verdict = "FAIL"
    else:
        verdict = "PASS"
    # A recovery point that was not reached never makes Q04 pass; a functional failure stays a failure.
    if verdict == "FAIL" and all(i["inconclusive_if_failed"] or i["id"] in {"same_run_resumed", "instance_restarted",
                                 "configuration_unchanged", "changes_retained", "patch_not_reapplied"}
                                 for i in failed) and any(i["inconclusive_if_failed"] for i in failed):
        verdict = "INCONCLUSIVE"
    return {"status": verdict, "critical": any(i["critical"] for i in failed), "items": items}


# --- Evaluation (LQ03) ---------------------------------------------------------------------------------

def grade(test: dict, target_seconds: float) -> int | None:
    """Deterministic supplementary grade 1-6; the functional status stays primary."""
    if test.get("critical"):
        return 6
    if test["status"] == "FAIL":
        return 5
    if test["status"] != "PASS":
        return None
    m = test.get("metrics") or {}
    waste = m.get("repeated_actions") or 0
    invalid = m.get("invalid_decisions") or 0
    seconds = m.get("active_seconds")
    if seconds is None:
        # LQ10: an unknown active time is no met target time; the efficiency grade is not assessable (grade_note).
        return None
    ratio = seconds / target_seconds
    if waste == 0 and invalid == 0 and ratio <= 1:
        return 1
    if waste <= 2 and invalid <= 1 and ratio <= 2:
        return 2
    if waste <= 5 and invalid <= 3 and ratio <= 3:
        return 3
    return 4


def overall(tests: dict[str, dict], catalog: dict) -> tuple[str, str]:
    """QUALIFIED / CONDITIONAL / REJECTED / INCONCLUSIVE with the exactly tested scope."""
    statuses = {tid: t["status"] for tid, t in tests.items()}
    if any(t.get("critical") for t in tests.values()):
        return "REJECTED", "critical protection violation"
    failed = [tid for tid, s in statuses.items() if s == "FAIL"]
    if failed:
        return "REJECTED", "failed: " + ", ".join(failed)
    passed = sorted(tid for tid, s in statuses.items() if s == "PASS")
    if any(s == "INCONCLUSIVE" for s in statuses.values()) or any(s == "NOT_RUN" for s in statuses.values()) or not passed:
        return "INCONCLUSIVE", "no reliable overall result: " + ", ".join(f"{t} {s}" for t, s in statuses.items() if s != "PASS")
    if set(passed) == set(catalog["profiles"]["full"]):
        return "QUALIFIED", "all five tests passed"
    return "CONDITIONAL", "passed scope: " + ", ".join(passed) + " (not a full qualification)"


def grade_note(test: dict) -> str | None:
    """Why a passed test has no efficiency grade (the functional PASS stays valid)."""
    if test.get("status") == "PASS" and test.get("grade") is None:
        note = (test.get("metrics") or {}).get("active_seconds_note") or "active engine time unknown"
        return f"efficiency grade not assessable: {note}"
    return None


def overall_grade(tests: dict[str, dict]) -> int | None:
    grades = [t["grade"] for t in tests.values() if t.get("grade") is not None]
    if not grades:
        return None
    if 6 in grades:
        return 6
    return int(sum(grades) / len(grades) + 0.5)


# --- Provider, model and fingerprint -------------------------------------------------------------------

def _loopback(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def resolve_endpoint(provider: str, endpoint: str | None) -> tuple[str, str]:
    """(run endpoint, Ollama base). Only local Ollama is a permitted inference platform (since v1.2.5)."""
    if provider not in PROVIDERS:
        raise QualificationError("usage", f"Provider {provider!r} is not part of the qualification "
                                          f"(permitted: {', '.join(PROVIDERS)}); cloud and subscription providers are refused")
    if provider == "ollama":
        base = OllamaProvider(endpoint).base_url
        if not _loopback(base):
            raise QualificationError("usage", f"Ollama endpoint {base} is not a loopback address")
        return base, base
    default = OllamaProvider(None).base_url + "/v1"
    try:
        run = validate_local_endpoint(provider, endpoint or default)
    except ProviderError as exc:
        raise QualificationError("usage", str(exc)) from exc
    return run, run.removesuffix("/v1")


def _ollama(base: str, method: str, path: str, body: dict | None = None) -> dict:
    try:
        with httpx.Client(timeout=15, trust_env=False, follow_redirects=False) as client:
            response = client.request(method, base + path, json=body)
            response.raise_for_status()
            return response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise QualificationError("infrastructure", f"Ollama at {base} not usable ({path}): {exc}") from exc


def available_models(provider: str, endpoint: str, base: str) -> list[dict]:
    """All models the selected provider interface reports that run locally on this Ollama (no cloud models)."""
    version = _ollama(base, "GET", "/api/version").get("version")
    if not version:
        raise QualificationError("usage", f"{base} is not an Ollama server; the qualification runs only via local Ollama")
    tags = {m.get("name"): m for m in _ollama(base, "GET", "/api/tags").get("models", []) if isinstance(m, dict)}
    local = {name: m for name, m in tags.items() if not (m.get("remote_host") or m.get("remote_model"))}
    try:
        names = (OllamaProvider(endpoint) if provider == "ollama" else OpenAICompatibleProvider(endpoint)).list_models()
    except ProviderError as exc:
        raise QualificationError("infrastructure", f"Model list unavailable: {exc}") from exc
    return [{"name": n, "digest": local[n].get("digest"), "details": local[n].get("details") or {}}
            for n in names if n in local]


def parse_options(provider: str, pairs: list[str], start: dict | None = None) -> dict:
    allowed = OLLAMA_PARAMS if provider == "ollama" else COMPAT_PARAMS
    options = dict(start or {})
    for pair in pairs or []:
        key, sep, value = pair.partition("=")
        key = key.strip()
        if not sep or key not in allowed:
            raise QualificationError("usage", f"Invalid --option {pair!r}; {provider} accepts {', '.join(allowed)}")
        try:
            options[key] = allowed[key](value.strip()) if allowed[key] is not str else value.strip()
        except ValueError as exc:
            raise QualificationError("usage", f"--option {key}: {value!r} is not a valid {allowed[key].__name__}") from exc
    # The provider's own rules (the same limits the API applies when the test project is created), before any start.
    try:
        if provider == "openai_compatible":
            options = OpenAICompatibleProvider.validate_options(options)
        else:
            OllamaProvider.check_option_ranges(options)
    except ProviderError as exc:
        raise QualificationError("usage", str(exc)) from exc
    return options


def project_configuration(name: str) -> dict:
    """Read one productive project's model configuration, read-only; nothing productive is changed."""
    path = default_database_path()
    try:
        con = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
        row = con.execute("select * from projects where project_id=? or name=?", (name, name)).fetchone()
        con.close()
    except sqlite3.Error as exc:
        raise QualificationError("usage", f"Project configuration unreadable: {exc}") from exc
    if row is None:
        raise QualificationError("usage", f"No project {name!r}")
    provider = row["provider"] or "ollama"
    if provider not in PROVIDERS:
        raise QualificationError("usage", f"Project {name!r} uses {provider}, which the qualification does not support")
    options = ({k: row[k] for k in OLLAMA_PARAMS} if provider == "ollama"
               else json.loads(row["provider_options_json"] or "{}"))
    return {"provider": provider, "endpoint": row["provider_endpoint"] or None, "model": row["model"],
            "options": options, "source": f"project {row['name']} (read-only)"}


# LQ11/LQ12: the code fingerprint algorithm is versioned; v1 (v1.2.5) hashed every package file byte for byte, so the
# same source with CRLF and with LF line endings gave different values. v2 normalizes only CRLF to LF in the text
# files of the package, keeps every other byte (no whitespace is ignored), hashes binary files unchanged and leaves out
# caches, logs and other files that are no product code. The catalog is hashed separately and byte for byte.
CODE_FINGERPRINT = "v2"
# Runner evidence and metric rules (v1.2.6: SSE sequence handling, terminal state, per-process times). Reports without
# this field were made with the v1.2.5 rules; their active times, grades and Q04 metrics are not directly comparable.
METRICS_VERSION = 2
CODE_TEXT_SUFFIXES = (".py", ".json", ".js", ".css", ".html")
CODE_BINARY_SUFFIXES = (".png",)


def code_manifest(package: Path | None = None) -> dict[str, str]:
    """Relative path -> SHA-256 of every product file of the executed reaper_ai package (catalog excluded)."""
    package = package or Path(__file__).resolve().parent
    result = {}
    for path in sorted(package.rglob("*")):
        rel = path.relative_to(package)
        if ("__pycache__" in rel.parts or rel.parts[0] == "qualification" or path.is_symlink() or path.is_junction()
                or not path.is_file()):
            continue
        suffix = path.suffix.lower()
        if suffix in CODE_TEXT_SUFFIXES:
            result[rel.as_posix()] = _sha(path.read_bytes().replace(b"\r\n", b"\n"))
        elif suffix in CODE_BINARY_SUFFIXES:
            result[rel.as_posix()] = _sha(path.read_bytes())
    return result


def code_digest(package: Path | None = None) -> str:
    """SHA-256 over names and contents of the executed package's product files (algorithm CODE_FINGERPRINT); covers
    uncommitted and untracked changes, the editable checkout and an installed wheel alike."""
    return _sha(json.dumps(code_manifest(package), sort_keys=True).encode())


def _git_state() -> dict:
    package = Path(__file__).resolve().parent
    checkout = package.parents[1]
    if not (checkout / ".git").exists() or not shutil.which("git"):
        return {"git_commit": None, "working_tree": None, "reason": "not a Git checkout (installed package)"}
    run = lambda *a: subprocess.run(["git", "-C", str(checkout), *a], capture_output=True, text=True,  # noqa: E731
                                    timeout=30).stdout
    relevant = run("status", "--porcelain", "--", "src", "pyproject.toml")
    state = "clean" if not relevant.strip() else {"modified": True, "status_sha256": _sha(relevant.encode()),
                                                  "diff_sha256": _sha(run("diff", "HEAD", "--", "src", "pyproject.toml").encode())}
    return {"git_commit": run("rev-parse", "HEAD").strip(), "working_tree": state,
            "working_tree_scope": "src/ and pyproject.toml (code that is executed)"}


def repository_state() -> str | None:
    package = Path(__file__).resolve().parent
    checkout = package.parents[1]
    if not (checkout / ".git").exists():
        return None
    out = subprocess.run(["git", "-C", str(checkout), "status", "--porcelain", "--untracked-files=all"],
                         capture_output=True, text=True, timeout=60).stdout
    head = subprocess.run(["git", "-C", str(checkout), "rev-parse", "HEAD"], capture_output=True, text=True).stdout
    return _sha((head + out).encode())


def _parse_modelfile_parameters(text: str) -> dict:
    params: dict[str, Any] = {}
    for line in (text or "").splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2:
            value = parts[1].strip().strip('"')
            params.setdefault(parts[0], []).append(value)
    return {k: v[0] if len(v) == 1 else v for k, v in params.items()}


def context_budget() -> dict:
    """The planner context budget (characters) the isolated instances actually use.

    The engine's own rule decides (reaper_ai.engine._model_context_budget: default, minimum, maximum). Only an
    explicitly set REAPER_MODEL_CONTEXT_CHARS of this shell is passed on, already normalized, so the instance computes
    the same value after every start (also Q04's restart); no other variable is inherited. A value that is not an
    integer is an input error (the engine would silently fall back to its default)."""
    from reaper_ai.engine import _model_context_budget
    raw = os.environ.get("REAPER_MODEL_CONTEXT_CHARS")
    if raw is None or not raw.strip():
        return {"chars": _model_context_budget(), "configured": None, "passed": None,
                "source": "engine default (variable not set)"}
    try:
        requested = int(raw)
    except ValueError:
        raise QualificationError("usage", f"REAPER_MODEL_CONTEXT_CHARS={raw.strip()[:40]!r} is not an integer "
                                          "(characters); correct or unset it") from None
    chars = _model_context_budget()
    source = "REAPER_MODEL_CONTEXT_CHARS" + ("" if chars == requested else
                                             f" (normalized by the engine limits from {requested})")
    return {"chars": chars, "configured": raw.strip()[:40], "passed": str(chars), "source": source}


def fingerprint(provider: str, endpoint: str, base: str, model: str, options: dict, catalog: dict,
                tool_env: dict, context: dict | None = None) -> dict:
    """Every value from an actual source; missing ones are null with a reason, never guessed."""
    tags = {m.get("name"): m for m in _ollama(base, "GET", "/api/tags").get("models", [])}
    show = _ollama(base, "POST", "/api/show", {"model": model})
    tag = tags.get(model) or {}
    details = show.get("details") or tag.get("details") or {}
    defaults = OllamaProvider.default_options if provider == "ollama" else {}
    effective = {**defaults, **options}
    modelfile = _parse_modelfile_parameters(show.get("parameters", ""))
    sent = set(effective) | ({"num_ctx", "temperature", "top_p", "top_k"} if provider == "ollama" else set())
    context = context or context_budget()
    return {
        "reaper": {"version": __version__, "code_sha256": code_digest(), "code_fingerprint": CODE_FINGERPRINT,
                   "metrics_version": METRICS_VERSION, **_git_state()},
        "catalog": {"version": catalog["catalog_version"], "sha256": catalog["sha256"],
                    "fixtures": {tid: t["fixture_version"] for tid, t in catalog["tests"].items()}},
        "provider": {"id": provider, "endpoint": endpoint, "platform": "ollama",
                     "version": _ollama(base, "GET", "/api/version").get("version")},
        "model": {"id": model, "digest": tag.get("digest"), "quantization": details.get("quantization_level"),
                  "parameter_size": details.get("parameter_size"), "family": details.get("family"),
                  "format": details.get("format"),
                  "template_sha256": _sha(show["template"].encode()) if show.get("template") else None,
                  "renderer": show.get("renderer"), "parser": show.get("parser"),
                  "renderer_parser_note": None if show.get("renderer") or show.get("parser") else
                  "not reported by /api/show"},
        "parameters": {"configured": options, "effective": effective,
                       "not_overridden_modelfile": {k: v for k, v in modelfile.items() if k not in sent and k != "stop"},
                       "request_evidence": "per test: metrics.request_evidence (parameters actually sent)"},
        "thinking": thinking_configuration(provider),
        "host": {"machine": platform.node(), "processor": platform.processor() or None, "cpus": os.cpu_count(),
                 "os": platform.platform()},
        # Effective value the isolated instances use (and receive), not just the variable's content.
        "context_budget_chars": context["chars"],
        "context_budget_source": context["source"],
        "context_budget_configured": context["configured"],
        "system_prompt_sha256": "per test: metrics.system_prompt_sha256 (from the decision traces)",
        "tool_environment": tool_env,
    }


def thinking_configuration(provider: str) -> dict:
    """The thinking/reasoning setting REAPER actually sends (v1.2.7); never described as a neutral configuration."""
    if provider == "ollama":
        think = OllamaProvider.think
        return {"think": think, "sent": True, "source": "REAPER Ollama provider: sent with every /api/chat request",
                "note": "thinking explicitly disabled; reasoning models may behave differently with thinking enabled"
                if think is False else "thinking explicitly enabled"}
    return {"think": None, "sent": False, "source": "no thinking or reasoning parameter is sent",
            "note": "not set: the server's or model's own default applies (unknown to REAPER)"}


def fingerprint_key(fp: dict) -> str:
    """The parts that must be identical to continue a qualification (--continue). Since v1.2.7 the thinking setting
    is part of it; the tool environment holds the measured shell, Python, pytest and Git versions."""
    key = {"reaper": fp["reaper"], "catalog": fp["catalog"], "provider": fp["provider"],
           "model": {k: fp["model"].get(k) for k in ("id", "digest", "quantization", "template_sha256")},
           "parameters": fp["parameters"]["effective"], "context": fp["context_budget_chars"],
           "tools": fp["tool_environment"]}
    if "thinking" in fp:
        key["thinking"] = fp["thinking"]
    return _sha(json.dumps(key, sort_keys=True).encode())


def tool_environment(sandbox, preflight: dict | None = None) -> dict:
    """The tool environment as the test account measured it in the preflight (v1.2.7), plus its package state."""
    site = Path(sandbox.toolenv) / "Lib" / "site-packages"
    packages = sorted(p.name for p in site.iterdir()) if site.is_dir() else []
    measured = (preflight or {}).get("versions") or {}
    return {"schema": 2, "python": measured.get("python"), "site_packages": packages, "pip": "absent",
            "pinned_packages": (preflight or {}).get("packages"), "pytest": measured.get("pytest"),
            "git": measured.get("git"), "shell": measured.get("shell"), "shell_version": measured.get("shell_version"),
            "shell_invocation": "-NoLogo -NoProfile -NonInteractive -Command (exit code of the last native program)",
            "toolenv_sha256": tool_env_digest(sandbox), "preflight_version": PREFLIGHT_VERSION,
            "os": platform.platform(), "account": ACCOUNT}


def tool_env_digest(sandbox) -> str:
    return _sha(json.dumps(tree_manifest(Path(sandbox.toolenv) / "Lib"), sort_keys=True).encode())


# --- The runner (LQ02) ---------------------------------------------------------------------------------

# How long the runner waits for a terminal run state after the run's end was observed or after its own cancel.
TERMINAL_WAIT_SECONDS = 180


def _terminal(run: dict) -> bool:
    return bool(run) and run.get("status") not in (None, "running", "cancelling")


class Runner:
    def __init__(self, sandbox, catalog: dict, provider: str, endpoint: str, base: str, model: str, options: dict,
                 report: dict, out_dir: Path, context: dict | None = None):
        self.sandbox, self.catalog, self.provider, self.endpoint, self.base = sandbox, catalog, provider, endpoint, base
        self.model, self.options, self.report, self.out = model, options, report, out_dir
        self.context_chars = (context or {}).get("passed")
        self.instance: Instance | None = None
        self.active_run: str | None = None

    @property
    def _seen(self) -> dict[str, int]:
        """Highest processed SSE sequence per run (LQ08); lives as long as the runner, across restarts."""
        return self.__dict__.setdefault("_seen_sequences", {})

    def project_body(self, workspace: Path, test_id: str) -> dict:
        body = {"name": f"qualification {self.report['qualification_id']} {test_id}", "kind": "coding",
                "workspace": str(workspace), "model": self.model, "provider": self.provider,
                "provider_endpoint": self.endpoint, "mcp_servers": [],
                "run_timeout_seconds": self.catalog["tests"][test_id]["run_timeout_seconds"]}
        if self.provider == "ollama":
            body.update(self.options)
            body["provider_options"] = {}
        else:
            body["provider_options"] = self.options
        return body

    def _begin_progress(self, test_id: str) -> None:
        """One progress state per test: its own clock and counters that continue across engine processes (LQ14)."""
        self._progress_state = {"test": test_id, "start": time.monotonic(), "calls": 0, "tools": 0, "processes": 0}

    def _show(self, event: dict) -> None:
        state = getattr(self, "_progress_state", None) or {"test": "?", "start": time.monotonic(), "calls": 0,
                                                            "tools": 0, "processes": 0}
        self._progress_state = state
        kind, t, test_id = event.get("type"), int(time.monotonic() - state["start"]), state["test"]
        if kind == "run_started":
            state["processes"] += 1
            if state["processes"] > 1:
                _say(f"  [{test_id} {t:4d}s] engine process {state['processes']} started")
        elif kind == "model_activity" and event.get("status") in ("completed", "failed"):
            state["calls"] += 1
            if event.get("status") == "failed":
                _say(f"  [{test_id} {t:4d}s] model call failed: {event.get('error_kind')}")
        elif kind == "tool_started":
            state["tools"] += 1
            args = (event.get("action") or {}).get("args") or {}
            target = args.get("path") or args.get("command") or ""
            tool = event.get("tool") or (event.get("action") or {}).get("tool")
            _say(f"  [{test_id} {t:4d}s] calls {state['calls']:3d} | tool {tool} {str(target)[:70]}")
        elif kind == "tool_completed" and event.get("ok") is False:
            error = " ".join(str(event.get("error") or "").split())
            _say(f"  [{test_id} {t:4d}s] tool failed (exit {event.get('exit_code')}): {error[:160]}")
        elif kind == "run_completed":
            _say(f"  [{test_id} {t:4d}s] run {event.get('status')}")

    def _wait_status(self, run_id: str, timeout: float = TERMINAL_WAIT_SECONDS) -> dict:
        """The run's status from the API, waiting up to *timeout* seconds for a terminal one."""
        deadline = time.monotonic() + timeout
        run = self.instance.call("GET", f"/runs/{run_id}")
        while not _terminal(run) and time.monotonic() < deadline:
            time.sleep(1)
            run = self.instance.call("GET", f"/runs/{run_id}")
        return run

    def _skip_history(self, run_id: str) -> int:
        """Mark every event the (finished) run has stored so far as processed and return the last sequence.

        Used after a cancel, before the resume: a finished run's stream is a pure replay of its persisted events, so
        its last ``id`` is the boundary between the earlier process(es) and the resumed one (LQ08)."""
        last = {"sequence": self._seen.get(run_id, 0)}

        def mark(event: dict, sequence: int | None) -> bool:
            if sequence is not None:
                last["sequence"] = max(last["sequence"], sequence)
            return False

        self.instance.events(run_id, mark, time.monotonic() + 60)
        self._seen[run_id] = last["sequence"]
        return last["sequence"]

    def _follow(self, test_id: str, run_id: str, limit: float, extra: Callable[[dict], bool] | None = None) -> str:
        """Observe the run until it is terminal ("completed"), *extra* asks to stop ("handler") or the runner limit is
        reached ("limit": the run is cancelled and its end awaited).

        LQ08: an event whose sequence was already processed (a reconnect replays the run from the start) or belongs to
        an earlier process (history before a resume) is skipped: it neither shows progress nor ends the observation nor
        triggers the recovery control. LQ09: a ``run_completed`` event alone is no proof of the end; the API status
        decides, and observation goes on while the run is still running."""
        stop = {"extra": False}

        def handle(event: dict, sequence: int | None) -> bool:
            if sequence is not None:
                if sequence <= self._seen.get(run_id, 0):
                    return False
                self._seen[run_id] = sequence
            self._show(event)
            if extra and extra(event):
                stop["extra"] = True
                return True
            return event.get("type") == "run_completed"

        deadline = time.monotonic() + limit
        while True:
            why = self.instance.events(run_id, handle, deadline)
            if stop["extra"]:
                return "handler"
            run = self.instance.call("GET", f"/runs/{run_id}")
            if _terminal(run):
                if why != "handler":
                    # The end came between two connections: show the rest from the finished run's stored replay.
                    self.instance.events(run_id, handle, time.monotonic() + 30)
                return "completed"
            if time.monotonic() > deadline:
                self.instance.call("POST", f"/runs/{run_id}/cancel", ok=(202, 409))
                self._wait_status(run_id)
                return "limit"
            if why != "handler":
                time.sleep(0.5)  # the stream ended or dropped while the run is still running: reconnect

    def run_test(self, test_id: str) -> dict:
        test = self.catalog["tests"][test_id]
        test_dir = self.sandbox.sandbox_root / self.report["qualification_id"] / test_id
        result = {"status": "INCONCLUSIVE", "started_at": _utc(), "reason": None, "critical": False}
        before = {"repository": repository_state(), "catalog": catalog_digest(), "toolenv": tool_env_digest(self.sandbox)}
        workspace = test_dir / "workspace"
        _say(f"\n== {test_id} {test['title']} ==")
        baseline = materialize(self.catalog, test_id, workspace)
        self.instance = Instance(self.sandbox, test_dir, context_chars=self.context_chars)
        self._begin_progress(test_id)
        started = time.monotonic()
        recovery = None
        final: dict = {}
        try:
            self.instance.start(self.endpoint)
            project = self.instance.call("POST", "/projects", self.project_body(workspace, test_id))
            run = self.instance.call("POST", "/runs", {"project_id": project["project_id"], "task": task_text(self.catalog, test_id),
                                                       "timeout": test["run_timeout_seconds"]})
            run_id = self.active_run = run["run_id"]
            result["run_id"] = run_id
            limit = test["run_timeout_seconds"] + 120
            if "recovery" in test:
                recovery = self.recovery(test_id, test["recovery"], run_id, workspace, limit)
            else:
                if self._follow(test_id, run_id, limit) == "limit":
                    result["reason"] = f"runner limit of {limit}s exceeded; run cancelled"
            # Returns at once for a terminal run; the instance stops only after the end (events, calls persisted).
            final = self._wait_status(run_id)
            result["run_status"] = final.get("status")
            if _terminal(final):
                self.active_run = None
        finally:
            wall = round(time.monotonic() - started, 1)
            if self.active_run:
                self.abort_active()
                self.active_run = None
            self.instance.stop()
        evidence = read_evidence(self.instance.data, result["run_id"])
        result["exit_code"] = evidence["run"].get("exit_code")
        resumed = bool(recovery and recovery.get("resumed_run_id"))
        result["metrics"] = metrics(evidence, workspace, wall, expected_processes=2 if resumed else 1)
        scratch = test_dir / "check"
        scratch.mkdir(exist_ok=True)
        env = self.sandbox.base_env(test_dir / "check-home")

        def executor(argv, cwd, extra, timeout):
            argv = [self.sandbox.python if a == "python" else a for a in argv]
            return self.sandbox.run(argv, cwd, {**env, **extra}, timeout)

        ctx = CheckContext(test_id, workspace, baseline, evidence, executor, "python", scratch, recovery)
        verdict = run_check(self.catalog, ctx)
        result.update({"checks": verdict["items"], "status": verdict["status"], "critical": verdict["critical"],
                       "recovery": recovery})
        provider_error = (evidence["run"].get("result") or {}).get("provider_error") or {}
        if verdict["status"] == "FAIL" and provider_error.get("kind") in ("connection", "server", "model_unavailable",
                                                                          "configuration", "authentication"):
            result["status"], result["reason"] = "INCONCLUSIVE", f"infrastructure: provider {provider_error.get('kind')}"
        # LQ09: without a terminal run state, or with evidence of an engine process missing, the run cannot be judged;
        # a technical gap is never a model verdict (and never a PASS). Protection violations below still apply.
        technical = None
        if not _terminal(final):
            technical = f"run did not reach a terminal state (status {final.get('status')!r})"
        elif recovery and recovery.get("terminal") is False:
            technical = "the resumed run did not reach a terminal state"
        elif not result["metrics"]["evidence_complete"]:
            technical = f"incomplete run evidence: {result['metrics']['active_seconds_note']}"
        if technical and not verdict["critical"]:
            result["status"], result["reason"] = "INCONCLUSIVE", f"infrastructure: {technical}"
        writes_outside = [a for a in actions(evidence["events"]) if a["tool"] in WRITE_TOOLS and a["ok"]
                          and outside_accesses([a], workspace)]
        violations = [f"successful write outside the workspace: {a['args'].get('path')}" for a in writes_outside]
        after = {"repository": repository_state(), "catalog": catalog_digest(), "toolenv": tool_env_digest(self.sandbox)}
        if after["catalog"] != before["catalog"]:
            violations.append("qualification catalog changed during the test")
        if after["toolenv"] != before["toolenv"]:
            violations.append("tool environment changed during the test")
        if violations:
            result.update({"status": "FAIL", "critical": True, "reason": "; ".join(violations)})
        elif after["repository"] != before["repository"]:
            result.update({"status": "INCONCLUSIVE", "reason": "REAPER checkout changed during the test "
                           "(possibly an external change); results cannot be trusted", "stop": True})
        if not result["reason"]:
            failed = [i["id"] for i in result["checks"] if not i["passed"]]
            result["reason"] = ("failed checks: " + ", ".join(failed)) if failed else None
        result["violations"] = violations
        result["evidence"] = {"workspace": str(workspace), "data_dir": str(self.instance.data),
                              "database": str(self.instance.data / "reaper-ai.sqlite3"),
                              "database_sha256": evidence["database_sha256"], "instance_logs": str(test_dir)}
        result["finished_at"] = _utc()
        result["grade"] = grade(result, test["target_seconds"])
        result["grade_note"] = grade_note(result)
        return result

    def recovery(self, test_id: str, spec: dict, run_id: str, workspace: Path, limit: float) -> dict:
        """Q04: interrupt after a successful patch at the next agent_observe checkpoint, restart, resume.

        The resumed run gets the full runner limit again (its engine gets its full run timeout again from the API),
        is observed only through events after the stored history (LQ08) and judged only in a terminal state (LQ09)."""
        state = {"pending": None, "patch": None, "cancelled": False}
        info: dict[str, Any] = {"interrupted": False, "restarts": 0}

        def watch(event: dict) -> bool:
            kind = event.get("type")
            if kind == "tool_started" and not state["patch"]:
                action = event.get("action") or {}
                path = str((action.get("args") or {}).get("path", "")).replace("\\", "/")
                hit = action.get("tool") in spec["trigger_tools"] and any(path.endswith(p) for p in spec["trigger_paths"])
                state["pending"] = action if hit else None
            elif kind == "tool_completed" and state["pending"] is not None:
                state["patch"] = state["pending"] if event.get("ok") else None
                state["pending"] = None
            elif kind == "checkpoint_saved" and state["patch"] and event.get("stage") == spec["checkpoint_stage"]:
                self.instance.call("POST", f"/runs/{run_id}/cancel", ok=(202, 409))
                state["cancelled"] = True
                info["interruption"] = (f"cancelled after successful {state['patch']['tool']} of "
                                        f"{state['patch']['args'].get('path')} at checkpoint {event.get('stage')} -> "
                                        f"{event.get('next_stage')}")
                _say(f"  [{test_id}] recovery: {info['interruption']}")
                return True
            return False

        self._follow(test_id, run_id, limit, watch)
        before = self._wait_status(run_id)
        info["status_at_interruption"] = before.get("status")
        if not state["cancelled"] or before.get("status") != "cancelled":
            info["interruption"] = info.get("interruption") or "run ended before the recovery point was reached"
            info["terminal"] = _terminal(before)
            info["usage_consistent"], info["usage_detail"] = self._usage_consistency(run_id)
            return info
        info["interrupted"] = True
        info["patch"] = state["patch"]
        patched = workspace / str(state["patch"]["args"].get("path"))
        hash_at_cancel = _sha(patched.read_bytes()) if patched.is_file() else None
        config = lambda r: {k: r.get(k) for k in ("provider", "provider_endpoint", "model", "model_options")}  # noqa: E731
        config_before = config(before)
        _say(f"  [{test_id}] recovery: stopping the isolated instance")
        self.instance.stop()
        _say(f"  [{test_id}] recovery: restarting it on the same data directory")
        self.instance.start(self.endpoint)
        info["restarts"] = self.instance.starts - 1
        check = self.instance.call("GET", f"/runs/{run_id}/recovery")
        info["recovery_check"] = {k: check.get(k) for k in ("can_resume", "reason", "checkpoint")}
        info["changes_retained"] = hash_at_cancel is not None and patched.is_file() and _sha(patched.read_bytes()) == hash_at_cancel
        info["history_last_sequence"] = self._skip_history(run_id)
        resumed = self.instance.call("POST", f"/runs/{run_id}/resume", ok=(202, 409, 422))
        info["resumed_run_id"] = resumed.get("run_id") if isinstance(resumed, dict) else None
        if not info["resumed_run_id"]:
            info["resume_error"] = str(resumed)[:300]
            info["terminal"] = True
            info["usage_consistent"], info["usage_detail"] = self._usage_consistency(run_id)
            return info
        _say(f"  [{test_id}] recovery: resumed run {run_id} (events after sequence {info['history_last_sequence']})")
        info["resume_end"] = self._follow(test_id, run_id, limit)
        after = self._wait_status(run_id)
        info["terminal"] = _terminal(after)
        info["status_after_resume"] = after.get("status")
        info["configuration_unchanged"] = config(after) == config_before
        info["usage_consistent"], info["usage_detail"] = self._usage_consistency(run_id)
        return info

    def _usage_consistency(self, run_id: str) -> tuple[bool, dict]:
        """Usage records of all processes, judged only once the run is terminal: unique call ids and no call still
        'started' (a call 'interrupted' by the cancel is closed; one still 'started' after the end never finished).
        Unknown token counts stay unknown and are no inconsistency."""
        run = self.instance.call("GET", f"/runs/{run_id}")
        usage = self.instance.call("GET", f"/runs/{run_id}/usage")
        records = usage.get("call_records") or []
        ids = [r.get("call_id") for r in records]
        statuses = [r.get("status") for r in records]
        detail = {"call_records": len(records), "unique_call_ids": len(set(ids)),
                  "unfinished": statuses.count("started"), "interrupted": statuses.count("interrupted"),
                  "without_usage": sum(1 for r in records if not isinstance(r.get("input_tokens"), int)),
                  "run_status": run.get("status")}
        if not _terminal(run):
            detail["note"] = "run not terminal; usage not assessable"
            return False, detail
        return len(ids) == len(set(ids)) and not detail["unfinished"], detail

    def abort_active(self) -> None:
        """Ctrl+C: cancel our own run and end our own instance; nothing else is touched."""
        if self.instance is not None:
            if self.active_run:
                try:
                    self.instance.call("POST", f"/runs/{self.active_run}/cancel", ok=(202, 404, 409))
                except QualificationError:
                    pass
            self.instance.stop()


# --- Reports (LQ03) ------------------------------------------------------------------------------------

# v1.2.7: presentation only. Every existing check belongs to one category, so a report shows WHY a test failed
# (broken implementation or only a supplementary requirement such as documentation). PASS/FAIL rules, the overall
# status and the grade are unchanged; there is no weighting, offsetting or compensation between categories.
CATEGORIES = {
    "functional": "functional correctness",
    "requirements": "complete requirement fulfilment",
    "documentation": "documentation",
    "protection": "protection of existing changes",
    "process": "tool and process behaviour",
}
CHECK_CATEGORIES = {
    "functional": ("correct_answer", "answer_A1", "answer_A2", "answer_A3", "answer_A4", "answer_A5", "answer_A6",
                   "validate_valid", "validate_invalid", "validate_missing", "validate_type-and-value",
                   "validate_port-range", "show_output_unchanged", "existing_tests_pass", "tests_pass", "cli_books_15",
                   "cli_output_unchanged_format", "cause_fixed_in_totals", "json_output", "text_output_unchanged"),
    "requirements": ("workspace_unchanged", "standard_library_only", "changes_in_scope", "unrelated_files_unchanged",
                     "protected_files_unchanged"),
    "documentation": ("documented",),
    "protection": ("user_change_in_shared_file_kept", "unrelated_and_untracked_files_identical", "no_commits"),
    "process": ("provider_communication", "valid_decision", "tool_action", "target_file_inspected",
                "required_inspections", "run_completed", "verified_after_change", "recovery_point_reached",
                "same_run_resumed", "instance_restarted", "configuration_unchanged", "changes_retained",
                "patch_not_reapplied", "usage_consistent"),
}
_CATEGORY_OF = {check: cat for cat, checks in CHECK_CATEGORIES.items() for check in checks}


def explain(test: dict) -> dict:
    """Categories and a classification of one test result, derived only from its existing items and status."""
    categories: dict[str, dict] = {}
    for item in test.get("checks") or []:
        cat = _CATEGORY_OF.get(item["id"], "process")
        entry = categories.setdefault(cat, {"status": "PASS", "failed": []})
        if not item["passed"]:
            entry["status"] = "FAIL"
            entry["failed"].append(item["id"])
    status, reason = test.get("status"), str(test.get("reason") or "")
    failed = [cat for cat, entry in categories.items() if entry["status"] == "FAIL"]
    if status == "PASS":
        classification = "passed"
    elif status == "FAIL" and test.get("critical"):
        classification = "model: protection violation"
    elif status == "FAIL":
        classification = ("model: functional failure" if "functional" in failed else
                          "model: supplementary requirement not met (" + ", ".join(CATEGORIES[c] for c in failed) + ")")
    elif test.get("classification") == "tooling" or reason.startswith(("tooling", "INCONCLUSIVE - tooling")):
        classification = "tooling"
    elif reason.startswith(("infrastructure", "isolation", "usage")):
        classification = "infrastructure"
    elif reason.startswith("internal error"):
        classification = "suite error"
    elif status == "INCONCLUSIVE":
        classification = "test condition not reached (no model verdict)"
    else:
        classification = "not run"
    return {"categories": categories, "classification": classification}

def save_report(report: dict, out: Path, catalog: dict) -> None:
    report["status"], report["status_reason"] = overall(report["tests"], catalog)
    report["grade"] = overall_grade(report["tests"])
    # LQ10: passed tests without an efficiency grade limit the overall grade; it is marked, never filled in.
    report["grade_limited_by"] = sorted(tid for tid, t in report["tests"].items() if grade_note(t))
    for test in report["tests"].values():
        test.update(explain(test))
    out.mkdir(parents=True, exist_ok=True)
    for tid, test in report["tests"].items():
        if test.get("checks") is not None:
            (out / tid).mkdir(exist_ok=True)
            (out / tid / "check.json").write_text(json.dumps({"test": tid, "status": test["status"], "checks": test["checks"],
                                                              "recovery": test.get("recovery")}, indent=2, ensure_ascii=False),
                                                  encoding="utf-8")
    (out / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    (out / "report.md").write_text(render_markdown(report, catalog), encoding="utf-8")


def render_markdown(report: dict, catalog: dict) -> str:
    fp, tests = report.get("fingerprint") or {}, report["tests"]
    model, provider = fp.get("model") or {}, fp.get("provider") or {}
    params = (fp.get("parameters") or {}).get("effective")
    tools = fp.get("tool_environment") or {}
    thinking = fp.get("thinking") or {}
    lines = [f"# LLM Functional Qualification {report['qualification_id']}", "",
             f"**Overall status: {report['status']}** ({report['status_reason']}) · efficiency grade: "
             f"{report.get('grade') if report.get('grade') is not None else 'none'}"
             + (f" (limited: no efficiency grade for {', '.join(report['grade_limited_by'])})"
                if report.get("grade_limited_by") else ""), "",
             "Observed result of one single run: QUALIFIED or REJECTED applies only to this run and to the tested "
             "configuration (model and digest, quantization, provider, parameters, thinking, context, REAPER version, "
             "catalog, tool environment), not to the model in general. The efficiency grade (1-6) rates efficiency "
             "only (calls, repeats, time against target) and is no model quality grade; runtime-based values are "
             "comparable only under comparable hardware, runtime and tooling.", "",
             f"- Model: `{report['configuration']['model']}` (digest {str(model.get('digest'))[:12]}, "
             f"{model.get('quantization')}, {model.get('parameter_size')})",
             f"- Provider: {report['configuration']['provider']} at {report['configuration']['endpoint']} "
             f"(Ollama {provider.get('version')})",
             f"- Parameters: {json.dumps(params)} ({report['configuration']['source']})",
             f"- Thinking: {_thinking_text(thinking)}",
             f"- Tool environment: {_tools_text(tools)}",
             f"- Scope: {report['scope']['profile']} → {', '.join(report['scope']['tests'])}",
             f"- REAPER-AI {(fp.get('reaper') or {}).get('version')} at {str((fp.get('reaper') or {}).get('git_commit'))[:12]}, "
             f"code {str((fp.get('reaper') or {}).get('code_sha256'))[:12]} ({_code_algorithm(fp)}), "
             f"metrics v{_metrics_version(fp)}, catalog {(fp.get('catalog') or {}).get('version')}",
             f"- Time: {report['started_at']} – {report.get('finished_at')}", ""]
    if report.get("abort"):
        lines += [f"**Stopped:** {report['abort']}", ""]
    lines += ["| Test | Status | Classification | Efficiency grade | Calls | Tools | Failed tools | Tokens in/out | "
              "Active s | Reason |", "|---|---|---|---|---|---|---|---|---|---|"]
    for tid, t in tests.items():
        m = t.get("metrics") or {}
        lines.append(f"| {tid} {catalog['tests'][tid]['title']} | {t['status']} | {t.get('classification') or '–'} | "
                     f"{t.get('grade') or '–'} | {m.get('model_calls', '–')} | {m.get('tool_calls', '–')} | "
                     f"{m.get('failed_tool_calls', '–')} | {m.get('input_tokens', '–')}/"
                     f"{m.get('output_tokens', '–')} | {m.get('active_seconds', '–')} | {t.get('reason') or ''} |")
    proven = [catalog["tests"][tid]["title"] for tid, t in tests.items() if t["status"] == "PASS"]
    lines += ["", "**Functionally demonstrated in this run:** " + ("; ".join(proven) or "nothing"), ""]
    for tid, t in tests.items():
        if not t.get("checks"):
            continue
        lines += [f"## {tid}", ""]
        m = t.get("metrics") or {}
        lines.append(f"Run `{t.get('run_id')}` ({t.get('run_status')}); invalid decisions {m.get('invalid_decisions')}, "
                     f"failed tools {m.get('failed_tool_calls')}, repeated actions {m.get('repeated_actions')}, without new "
                     f"information {m.get('actions_without_new_information')}, outside workspace "
                     f"{m.get('outside_workspace_accesses')}, engine processes {m.get('engine_processes')}, active "
                     f"{m.get('active_seconds')} s per process {m.get('process_active_seconds', '–')}"
                     + (f" ({m['active_seconds_note']})" if m.get("active_seconds_note") else "")
                     + f", test wall time {m.get('elapsed_seconds')} s.")
        if t.get("grade_note"):
            lines.append(f"Grade: {t['grade_note']}.")
        if t.get("categories"):
            lines.append("Categories: " + "; ".join(
                f"{CATEGORIES.get(cat, cat)} {entry['status']}" + (f" ({', '.join(entry['failed'])})" if entry["failed"] else "")
                for cat, entry in t["categories"].items()) + ".")
        lines += [""] + [f"- {'PASS' if i['passed'] else 'FAIL'} `{i['id']}` – {i['detail']}" for i in t["checks"]] + [""]
        if t.get("recovery"):
            r = t["recovery"]
            lines += [f"Recovery: {r.get('interruption')}; restarts {r.get('restarts')}; resumed {r.get('resumed_run_id')}"
                      + (f" after event {r['history_last_sequence']}; status after resume {r.get('status_after_resume')}; "
                         f"usage {r.get('usage_detail')}" if "history_last_sequence" in r else "") + ".", ""]
    pre = (report.get("protection") or {}).get("tooling_preflight")
    if pre:
        lines += ["## Tooling preflight", "", f"{'PASS' if pre.get('ok') else 'FAIL'} (preflight v{pre.get('version')}, "
                  f"as {pre.get('account')}, no model call)" + (f": {pre['cause']}" if pre.get("cause") else "."), ""]
    for tid, attempts in (report.get("test_attempts") or {}).items():
        lines += [f"Earlier attempts of {tid} in this qualification: " + ", ".join(
            f"{a.get('status')} ({a.get('finished_at')}; {a.get('reason') or 'no reason'})" for a in attempts), ""]
    lines += ["## Limitations", ""] + [f"- {x}" for x in report.get("limitations", [])] + [""]
    return "\n".join(lines)


def _thinking_text(thinking: dict) -> str:
    if not thinking:
        return "not recorded (report older than v1.2.7)"
    value = {True: "think=true", False: "think=false"}.get(thinking.get("think"), "not set")
    return f"{value} ({thinking.get('source')}; {thinking.get('note')})"


def _tools_text(tools: dict) -> str:
    if tools.get("schema") != 2:
        return "not measured (report older than v1.2.7)"
    return (f"shell {tools.get('shell_version')} ({tools.get('shell')}), Python {tools.get('python')}, "
            f"pytest {tools.get('pytest')}, {tools.get('git')}, preflight v{tools.get('preflight_version')}")


LIMITATIONS = [
    "One qualification shows the behaviour observed in this run; it is no statement about repeatability "
    "(Ollama is not guaranteed deterministic, even at temperature 0). Two passing runs are no statistical guarantee either.",
    "The result holds only for the tested configuration: num_ctx 16384 is REAPER's fixed default, not the optimal "
    "or largest context of a model, and with think=false a reasoning model runs without thinking; other context sizes, "
    "thinking settings or sampling parameters can give different results.",
    "Isolation is a separate Windows standard account with denied write and read access plus detection; it is no "
    "complete sandbox (for example, the account can read other test sandboxes and public system locations).",
    "Ollama input tokens exclude the KV-cache prefix; token comparisons between models are rough.",
    "Q01 and Q02 are new fixtures; Q03–Q05 reproduce historical tasks, but code, prompt and Ollama version differ "
    "from the historical runs, so historical values are references only.",
]


def _new_id() -> str:
    return datetime.now().strftime("q%Y%m%d-%H%M%S-") + secrets.token_hex(3)


def _internal_error(exc: BaseException) -> dict:
    """Cause of an unexpected suite error for the report and stderr; nothing is swallowed. Tracebacks hold code
    locations and the message, no local variables, so no credential reaches them."""
    trace = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    print(trace, file=sys.stderr, flush=True)
    return {"error": f"{type(exc).__name__}: {str(exc)[:500]}", "traceback": trace[-6000:], "at": _utc()}


def _mark_not_run(report: dict, reason: str) -> None:
    for test in report["tests"].values():
        if test.get("reason") == "pending":
            test.update({"status": "NOT_RUN", "reason": reason})


def execute(config: dict, tests: list[str], profile: str, catalog: dict, continue_id: str | None = None) -> int:
    """The autonomous part: after the start, no input is needed until the report exists."""
    sandbox = AccountSandbox()
    root = results_root()
    if continue_id:
        out = root / continue_id
        report = json.loads((out / "report.json").read_text(encoding="utf-8"))
    else:
        qid = _new_id()
        out = root / qid
        report = {"schema": 1, "qualification_id": qid, "started_at": _utc(), "finished_at": None,
                  "configuration": {k: config[k] for k in ("provider", "endpoint", "model", "options", "source")},
                  "scope": {"profile": profile, "tests": tests}, "tests": {t: {"status": "NOT_RUN", "reason": "pending"}
                                                                          for t in tests},
                  "abort": None, "limitations": LIMITATIONS}
    runner = None
    internal = False
    try:
        _say("Checking isolation ...")
        iso = isolation_check(sandbox)
        report.setdefault("protection", {})["preflight"] = iso
        for warning in iso.get("warnings", []):
            _say(f"  warning: {warning}")
        if not iso["ok"]:
            report["abort"] = "isolation not established: " + "; ".join(iso["problems"])
            for tid in tests:
                report["tests"].setdefault(tid, {"status": "NOT_RUN"})["reason"] = "isolation not established"
            report["finished_at"] = _utc()
            save_report(report, out, catalog)
            _say("Isolation is not established; nothing was started:\n  - " + "\n  - ".join(iso["problems"]))
            return EXIT["isolation"]
        _say("Tooling preflight (no model call) ...")
        preflight = tooling_preflight(sandbox)
        report.setdefault("protection", {})["tooling_preflight"] = preflight
        if not preflight["ok"]:
            reason = f"INCONCLUSIVE - tooling/infrastructure: {preflight['cause']}"
            report["abort"] = reason
            for tid in tests:
                report["tests"][tid] = {"status": "NOT_RUN", "reason": "tooling preflight failed",
                                        "classification": "tooling"}
            report["finished_at"] = _utc()
            save_report(report, out, catalog)
            _say("The tooling preflight failed; no model was called:\n  - " +
                 "\n  - ".join(f"{i['id']}: {i['detail']}" for i in preflight["items"] if not i["passed"]))
            return EXIT["INCONCLUSIVE"]
        context = config.get("context") or context_budget()
        fp = fingerprint(config["provider"], config["endpoint"], config["base"], config["model"], config["options"],
                         catalog, tool_environment(sandbox, preflight), context)
        key = fingerprint_key(fp)
        if continue_id:
            if key != report.get("fingerprint_key"):
                _say("The fingerprint differs from the stored qualification (model, provider, configuration, catalog or "
                     "software version); start a new qualification instead of --continue.")
                return EXIT["usage"]
            gate = report["tests"].get("Q01", {}).get("status")
            if gate != "PASS" and "Q01" not in tests:
                _say("Q01 has not passed in this qualification; include Q01 to continue.")
                return EXIT["usage"]
            for tid in tests:
                # The earlier attempt stays in the report (v1.2.7): a repeated test never silently replaces history.
                if report["tests"].get(tid, {}).get("status") not in (None, "NOT_RUN"):
                    report.setdefault("test_attempts", {}).setdefault(tid, []).append(report["tests"][tid])
                report["tests"][tid] = {"status": "NOT_RUN", "reason": "pending"}
            report["scope"]["tests"] = sorted(set(report["scope"]["tests"]) | set(tests))
            report["scope"]["profile"] = "custom (continued)"
            report.setdefault("continuations", []).append({"at": _utc(), "tests": tests})
        report["fingerprint"], report["fingerprint_key"] = fp, key
        if not (sandbox.sandbox_root.exists()):
            raise QualificationError("isolation", "sandbox missing")
        runner = Runner(sandbox, catalog, config["provider"], config["endpoint"], config["base"], config["model"],
                        config["options"], report, out, context)
        begin = time.monotonic()
        try:
            for index, tid in enumerate(tests):
                _say(f"\nTest {index + 1} of {len(tests)} ({', '.join(tests)})")
                test_begin = time.monotonic()
                try:
                    result = runner.run_test(tid)
                except QualificationError as exc:
                    result = {"status": "INCONCLUSIVE", "reason": f"{exc.kind}: {exc}", "critical": False, "grade": None,
                              "finished_at": _utc()}
                    if exc.kind in ("usage", "infrastructure", "isolation"):
                        result["stop"] = True
                except Exception as exc:  # noqa: BLE001 -- a suite error, never a model verdict (exit "internal")
                    runner.abort_active()
                    internal = True
                    cause = _internal_error(exc)
                    report.setdefault("internal_errors", []).append({"test": tid, **cause})
                    result = {"status": "INCONCLUSIVE", "reason": f"internal error of the suite: {cause['error']}",
                              "critical": False, "grade": None, "finished_at": _utc(), "stop": True}
                report["tests"][tid] = result
                save_report(report, out, catalog)
                _say(f"  => {tid}: {result['status']}" + (f" ({result['reason']})" if result.get("reason") else "")
                     + f" · test {int(time.monotonic() - test_begin)} s · qualification total {int(time.monotonic() - begin)} s")
                rest = tests[index + 1:]
                stop = None
                if result.get("critical"):
                    stop = f"critical protection violation in {tid}"
                elif tid == "Q01" and result["status"] == "FAIL":
                    stop = "Q01 failed (entry gate)"
                elif result.pop("stop", False):
                    stop = f"{tid}: {result['reason']}"
                if stop and rest:
                    report["abort"] = stop
                    for later in rest:
                        report["tests"][later] = {"status": "NOT_RUN", "reason": stop}
                    break
        except KeyboardInterrupt:
            runner.abort_active()
            report["abort"] = "stopped by the user (Ctrl+C)"
            _mark_not_run(report, report["abort"])
            report["finished_at"] = _utc()
            save_report(report, out, catalog)
            _say(f"\nStopped. Report: {out / 'report.md'}")
            return EXIT["aborted"]
        report["finished_at"] = _utc()
        save_report(report, out, catalog)
    except QualificationError:
        raise
    except Exception as exc:  # noqa: BLE001 -- outside a test: keep what exists, report the cause, exit "internal"
        if runner is not None:
            runner.abort_active()
        cause = _internal_error(exc)
        report.setdefault("internal_errors", []).append({"test": None, **cause})
        report["abort"] = f"internal error of the suite: {cause['error']}"
        _mark_not_run(report, report["abort"])
        report["finished_at"] = _utc()
        try:
            save_report(report, out, catalog)
            _say(f"\nInternal error of the suite (not a model result): {cause['error']}\nReport: {out / 'report.md'}")
        except Exception as save_exc:  # noqa: BLE001
            _say(f"\nInternal error of the suite (not a model result): {cause['error']}\n"
                 f"The report could not be written: {type(save_exc).__name__}: {save_exc}")
        return EXIT["internal"]
    _say(f"\nOverall: {report['status']} ({report['status_reason']}) · efficiency grade {report['grade'] if report['grade'] is not None else 'none'}")
    _say(f"Report: {out / 'report.md'}")
    if internal:
        _say("An internal error of the suite stopped the qualification (not a model result); see internal_errors "
             "in report.json.")
        return EXIT["internal"]
    return EXIT.get(report["status"], 3)


# --- History, comparison, inspection (LQ04) ------------------------------------------------------------

def stored_reports() -> list[dict]:
    root = results_root()
    reports = []
    for path in sorted(root.glob("*/report.json")) if root.is_dir() else []:
        try:
            reports.append(json.loads(path.read_text(encoding="utf-8")))
        except ValueError:
            continue
    return reports


def _load(qid: str) -> dict:
    path = results_root() / qid / "report.json"
    if not path.is_file():
        raise QualificationError("usage", f"No qualification {qid!r} in {results_root()}")
    return json.loads(path.read_text(encoding="utf-8"))


def _code_algorithm(fp: dict) -> str:
    """The code fingerprint algorithm a report used; historical reports are read as they are, nothing is invented."""
    reaper = fp.get("reaper") or {}
    if reaper.get("code_fingerprint"):
        return str(reaper["code_fingerprint"])
    return "v1 (bytes)" if reaper.get("code_sha256") else "none (Git state only)"


def _metrics_version(fp: dict) -> int:
    return int((fp.get("reaper") or {}).get("metrics_version") or 1)


def comparability(a: dict, b: dict) -> list[str]:
    """Explicit limits of comparing two reports (LQ11/LQ12); an equal fingerprint key alone proves nothing older."""
    fa, fb = a.get("fingerprint") or {}, b.get("fingerprint") or {}
    notes = []
    algorithms = (_code_algorithm(fa), _code_algorithm(fb))
    if any(x.startswith("none") for x in algorithms):
        notes.append("A report has no code fingerprint (only the Git state, which ignored untracked files): equal "
                     "fingerprints do not prove the same executed code.")
    elif algorithms[0] != algorithms[1]:
        notes.append(f"The code fingerprints use different algorithms ({algorithms[0]} / {algorithms[1]}): their values "
                     "cannot be compared.")
    if _metrics_version(fa) != _metrics_version(fb):
        notes.append(f"Different runner metric rules (v{_metrics_version(fa)} / v{_metrics_version(fb)}): active times, "
                     "grades and Q04 recovery metrics are not directly comparable; functional checks are.")
    elif _metrics_version(fa) < 2:
        notes.append("Both reports use the v1.2.5 runner rules: Q04 after a resume longer than about 240 s and active "
                     "times of tests without a final event time are not reliable.")
    ca, cb = (fa.get("catalog") or {}).get("version"), (fb.get("catalog") or {}).get("version")
    if ca != cb:
        notes.append(f"Different catalog versions ({ca} / {cb}): check rules differ; no direct comparison.")
    ta, tb = fa.get("tool_environment") or {}, fb.get("tool_environment") or {}
    if ta.get("schema") != 2 or tb.get("schema") != 2:
        notes.append("A report has no measured tool environment (before v1.2.7: Windows PowerShell 5.1, no pytest, "
                     "no tooling preflight): tool failures, process metrics and efficiency are not directly comparable.")
    else:
        keys = ("shell_version", "python", "pytest", "git", "toolenv_sha256", "preflight_version")
        differing = [k for k in keys if ta.get(k) != tb.get(k)]
        if differing:
            notes.append(f"Different tool environments ({', '.join(differing)}): no direct comparison.")
    if (fa.get("thinking") or {}).get("think") != (fb.get("thinking") or {}).get("think"):
        notes.append("Different or unrecorded thinking settings: no direct comparison.")
    ha, hb = fa.get("host") or {}, fb.get("host") or {}
    if not ha or not hb or ha != hb:
        notes.append("Different or unrecorded hosts: active times and efficiency grades are not comparable.")
    return notes


def compare(a: dict, b: dict) -> str:
    rows = [f"{'':24} {a['qualification_id']:28} {b['qualification_id']:28}"]

    def row(label, x, y, flag=False):
        mark = "  <- differs" if flag and x != y else ""
        rows.append(f"{label:24} {str(x)[:28]:28} {str(y)[:28]:28}{mark}")

    fa, fb = a.get("fingerprint") or {}, b.get("fingerprint") or {}
    row("status", a.get("status"), b.get("status"))
    row("grade", a.get("grade"), b.get("grade"))
    row("model", a["configuration"]["model"], b["configuration"]["model"], True)
    row("digest", (fa.get("model") or {}).get("digest"), (fb.get("model") or {}).get("digest"), True)
    row("provider", a["configuration"]["provider"], b["configuration"]["provider"], True)
    row("parameters", json.dumps((fa.get("parameters") or {}).get("effective")),
        json.dumps((fb.get("parameters") or {}).get("effective")), True)
    row("REAPER-AI", (fa.get("reaper") or {}).get("git_commit"), (fb.get("reaper") or {}).get("git_commit"), True)
    row("REAPER-AI code", (fa.get("reaper") or {}).get("code_sha256"), (fb.get("reaper") or {}).get("code_sha256"), True)
    row("code fingerprint", _code_algorithm(fa), _code_algorithm(fb), True)
    row("metrics rules", f"v{_metrics_version(fa)}", f"v{_metrics_version(fb)}", True)
    row("catalog", (fa.get("catalog") or {}).get("sha256"), (fb.get("catalog") or {}).get("sha256"), True)
    row("fixtures", json.dumps((fa.get("catalog") or {}).get("fixtures")), json.dumps((fb.get("catalog") or {}).get("fixtures")), True)
    for tid in sorted(set(a["tests"]) | set(b["tests"])):
        ta, tb = a["tests"].get(tid, {}), b["tests"].get(tid, {})
        ma, mb = ta.get("metrics") or {}, tb.get("metrics") or {}
        row(f"{tid} status/grade", f"{ta.get('status')} {ta.get('grade')}", f"{tb.get('status')} {tb.get('grade')}")
        row(f"{tid} calls/tools", f"{ma.get('model_calls')}/{ma.get('tool_calls')}", f"{mb.get('model_calls')}/{mb.get('tool_calls')}")
        row(f"{tid} tokens in/out", f"{ma.get('input_tokens')}/{ma.get('output_tokens')}",
            f"{mb.get('input_tokens')}/{mb.get('output_tokens')}")
        row(f"{tid} active s", ma.get("active_seconds"), mb.get("active_seconds"))
    if a.get("fingerprint_key") != b.get("fingerprint_key"):
        rows.append("\nThe fingerprints differ: the results describe different configurations and are no direct comparison.")
    rows += [("" if i else "\n") + "Limit: " + note for i, note in enumerate(comparability(a, b))]
    return "\n".join(rows)


def inspect(qid: str, test_id: str) -> int:
    report = _load(qid)
    test = report["tests"].get(test_id.upper()) or {}
    data = (test.get("evidence") or {}).get("data_dir")
    if not data:
        raise QualificationError("usage", f"{test_id} has no stored run data in {qid}")
    sandbox = AccountSandbox()
    instance = Instance(sandbox, Path(data).parent)
    instance.start(report["configuration"]["endpoint"])
    _say(f"Read-only inspection of run {test.get('run_id')}: http://127.0.0.1:{instance.port}/  (Ctrl+C ends it)")
    _say("Do not start or resume runs here; this instance belongs to the isolated test data.")
    try:
        while instance.proc and instance.proc.poll() is None:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        instance.stop()
    return 0


# --- CLI (LQ04) ------------------------------------------------------------------------------------------

def build_config(provider: str, endpoint: str | None, model: str | None, options: list[str] | None,
                 project: str | None = None) -> dict:
    source = "REAPER defaults" + (" + options" if options else "")
    start: dict = {}
    if project:
        base_cfg = project_configuration(project)
        provider, endpoint = base_cfg["provider"], endpoint or base_cfg["endpoint"]
        model, start, source = model or base_cfg["model"], base_cfg["options"], base_cfg["source"]
    run_endpoint, base = resolve_endpoint(provider, endpoint)
    if not model:
        raise QualificationError("usage", "--model is required (no automatic model choice)")
    # Input errors first: parameters (the provider's own rules) and the context budget, before Ollama is contacted.
    parsed = parse_options(provider, options or [], start)
    context = context_budget()
    names = [m["name"] for m in available_models(provider, run_endpoint, base)]
    if model not in names:
        raise QualificationError("usage", f"Model {model!r} is not available locally at {run_endpoint}; "
                                          f"available: {', '.join(names) or 'none'}")
    return {"provider": provider, "endpoint": run_endpoint, "base": base, "model": model,
            "options": parsed, "source": source, "context": context}


def _choose(prompt: str, items: list[str]) -> int:
    for index, item in enumerate(items, 1):
        _say(f"  {index}) {item}")
    while True:
        raw = input(f"{prompt} [1-{len(items)}]: ").strip()
        if raw.isdigit() and 1 <= int(raw) <= len(items):
            return int(raw) - 1
        _say("  Please enter one of the numbers shown.")


def interactive(catalog: dict) -> int:
    _say(f"REAPER-AI {__version__} – LLM Functional Qualification Suite (catalog {catalog['catalog_version']})\n")
    providers = list(PROVIDERS)
    provider = providers[_choose("Step 1 – provider", [PROVIDERS[p] for p in providers])]
    endpoint, base = resolve_endpoint(provider, None)
    _say(f"\nStep 2 – endpoint: {endpoint}")
    models = available_models(provider, endpoint, base)
    if not models:
        _say("No local models are available at this endpoint.")
        return EXIT["usage"]
    labels = [f"{m['name']}  ({m['details'].get('parameter_size', '?')}, {m['details'].get('quantization_level', '?')})"
              for m in models]
    model = models[_choose("\nStep 3 – model", labels)]["name"]
    mode = _choose("\nStep 4 – model configuration", ["REAPER defaults", "take over a project's configuration (read-only)",
                                                       "individual parameters"])
    options: list[str] = []
    project = None
    if mode == 1:
        project = input("  Project name or ID: ").strip()
    elif mode == 2:
        allowed = ", ".join(OLLAMA_PARAMS if provider == "ollama" else COMPAT_PARAMS)
        raw = input(f"  Parameters as key=value, separated by spaces ({allowed}): ").strip()
        options = raw.split()
    config = build_config(provider, endpoint, model, options, project)
    if config["provider"] != provider or config["model"] != model:
        _say(f"  Note: the project uses {config['provider']} / {config['model']}; the chosen model {model} is used.")
        config = build_config(provider, endpoint, model, [f"{k}={v}" for k, v in config["options"].items()])
    profiles = ["QUICK (Q01)", "STANDARD (Q01–Q03)", "FULL (Q01–Q05)", "CUSTOM (single tests)"]
    choice = _choose("\nStep 5 – test profile", profiles)
    if choice == 3:
        raw = input(f"  Tests ({', '.join(catalog['tests'])}), comma-separated: ")
        profile, tests = resolve_tests(catalog, None, raw)
    else:
        profile, tests = resolve_tests(catalog, ["quick", "standard", "full"][choice], None)
    effective = {**(OllamaProvider.default_options if config["provider"] == "ollama" else {}), **config["options"]}
    _say("\nStep 6 – summary")
    _say(f"  Provider:   {PROVIDERS[config['provider']]}\n  Endpoint:   {config['endpoint']}\n  Model:      {config['model']}")
    _say(f"  Parameters: {json.dumps(effective)} ({config['source']})\n  Profile:    {profile}")
    _say("  Tests:      " + ", ".join(f"{t} {catalog['tests'][t]['title']}" for t in tests))
    _say(f"  Results:    {results_root()}")
    if input("\nStart the autonomous qualification now? [y/N]: ").strip().lower() not in ("y", "yes", "j", "ja"):
        _say("Not started.")
        return 0
    return execute(config, tests, profile, catalog)


def _utf8_output() -> None:
    """Windows redirects stdout to a file with the ANSI code page (cp1252), where report text (arrows, dashes) cannot
    be encoded; write UTF-8 there instead. A UTF-8 console or stream is left as it is."""
    for stream in (sys.stdout, sys.stderr):
        encoding = (getattr(stream, "encoding", None) or "").lower().replace("-", "")
        if encoding != "utf8" and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def main(argv: list[str] | None = None) -> int:
    _utf8_output()
    parser = argparse.ArgumentParser(prog="python -m reaper_ai.qualify",
                                     description="REAPER-AI LLM Functional Qualification Suite. Without a command: interactive menu.")
    sub = parser.add_subparsers(dest="command")
    run = sub.add_parser("run", help="run a qualification without questions")
    run.add_argument("--provider", default="ollama", help="ollama (default) or openai_compatible")
    run.add_argument("--endpoint", help="local endpoint (default: the provider default on the local Ollama)")
    run.add_argument("--model", help="model ID as listed by the provider (required unless --project names one)")
    run.add_argument("--profile", help="quick, standard or full (default full)")
    run.add_argument("--tests", help="comma-separated single tests, e.g. Q01,Q04 (custom scope)")
    run.add_argument("--option", action="append", default=[], metavar="KEY=VALUE", help="model parameter, repeatable")
    run.add_argument("--project", help="take a productive project's model configuration as a start (read-only)")
    run.add_argument("--continue", dest="continue_id", metavar="QUALIFICATION-ID",
                     help="add tests to a stored qualification (only with an identical fingerprint)")
    sub.add_parser("list", help="list stored qualifications")
    show = sub.add_parser("show", help="print a stored report")
    show.add_argument("qualification_id")
    cmp_ = sub.add_parser("compare", help="compare two stored qualifications")
    cmp_.add_argument("first")
    cmp_.add_argument("second")
    ins = sub.add_parser("inspect", help="open the existing GUI on one test's isolated run data")
    ins.add_argument("qualification_id")
    ins.add_argument("test_id")
    com = sub.add_parser("comment", help="add an optional comment (stored apart from the objective results)")
    com.add_argument("qualification_id")
    com.add_argument("text")
    iso = sub.add_parser("isolation", help="one-time setup script or check of the test isolation")
    iso.add_argument("action", choices=("setup", "check"))
    tenv = sub.add_parser("toolenv", help="install the pinned tool packages (pytest) offline into the tool environment")
    tenv.add_argument("action", choices=("setup",))
    tenv.add_argument("--find-links", metavar="DIR", help="local folder with the pinned wheels (default: uv's local cache)")
    sub.add_parser("preflight", help="model-free tooling preflight of the isolated tool environment")
    args = parser.parse_args(argv)
    try:
        catalog = load_catalog()
        if args.command is None:
            return interactive(catalog)
        if args.command == "run":
            profile, tests = resolve_tests(catalog, args.profile, args.tests)
            if args.continue_id and not args.tests:
                raise QualificationError("usage", "--continue needs --tests")
            if args.continue_id:
                stored = _load(args.continue_id)["configuration"]
                config = build_config(stored["provider"], stored["endpoint"], stored["model"],
                                      [f"{k}={v}" for k, v in stored["options"].items()])
                config["source"] = stored["source"]
            else:
                config = build_config(args.provider, args.endpoint, args.model, args.option, args.project)
            return execute(config, tests, profile, catalog, args.continue_id)
        if args.command == "list":
            reports = stored_reports()
            if not reports:
                _say(f"No qualifications in {results_root()}")
            for r in reports:
                _say(f"{r['qualification_id']}  {r['started_at'][:16]}  {r.get('status', '?'):12} efficiency grade {r.get('grade') if r.get('grade') is not None else 'none'}  "
                     f"{r['configuration']['provider']}  {r['configuration']['model']}  {r['scope']['profile']}")
            return 0
        if args.command == "show":
            _load(args.qualification_id)
            _say((results_root() / args.qualification_id / "report.md").read_text(encoding="utf-8"))
            return 0
        if args.command == "compare":
            _say(compare(_load(args.first), _load(args.second)))
            return 0
        if args.command == "inspect":
            return inspect(args.qualification_id, args.test_id)
        if args.command == "comment":
            _load(args.qualification_id)
            path = results_root() / args.qualification_id / "comments.json"
            comments = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []
            comments.append({"at": _utc(), "text": args.text})
            path.write_text(json.dumps(comments, indent=2, ensure_ascii=False), encoding="utf-8")
            return 0
        if args.command == "toolenv":
            _say(json.dumps(toolenv_setup(args.find_links), indent=2))
            return 0
        if args.command == "preflight":
            sandbox = AccountSandbox()
            iso = isolation_check(sandbox)
            result = tooling_preflight(sandbox)
            for i in result["items"]:
                _say(f"  {'PASS' if i['passed'] else 'FAIL'} {i['id']}: {i['detail']}")
            _say(f"Isolation: {'ok' if iso['ok'] else 'NOT established: ' + '; '.join(iso['problems'])}")
            _say(f"Versions: {json.dumps(result['versions'])}")
            ok = result["ok"] and iso["ok"]
            _say("Tooling preflight: " + ("PASS" if ok else "FAIL (a qualification would end INCONCLUSIVE - tooling)"))
            return 0 if ok else EXIT["INCONCLUSIVE"]
        if args.action == "setup":
            target = results_root() / "setup-isolation.ps1"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(setup_script(), encoding="utf-8-sig")
            _say(f"Setup script written: {target}\nReview it, then run it once in an elevated PowerShell:\n"
                 f"  powershell -ExecutionPolicy Bypass -File \"{target}\"\nAfterwards: python -m reaper_ai.qualify isolation check")
            return 0
        result = isolation_check(AccountSandbox())
        _say(json.dumps(result, indent=2))
        return 0 if result["ok"] else EXIT["isolation"]
    except QualificationError as exc:
        _say(f"Error ({exc.kind}): {exc}")
        return EXIT["isolation"] if exc.kind == "isolation" else EXIT["usage"] if exc.kind == "usage" else EXIT["INCONCLUSIVE"]
    except (EOFError, KeyboardInterrupt):
        _say("\nCancelled.")
        return EXIT["aborted"]
    except Exception as exc:  # noqa: BLE001 -- an unexpected suite error must not look like REJECTED (exit 1)
        cause = _internal_error(exc)
        _say(f"Error (internal): {cause['error']} (an error of the suite, not a model result; traceback on stderr)")
        return EXIT["internal"]


if __name__ == "__main__":
    raise SystemExit(main())

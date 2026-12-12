# Copyright (c) 2026 Robert Backhaus

"""System-level tools for REAPER-AI: shell execution and Python discovery."""

import subprocess
import os
import sys
import shutil
import signal
from pathlib import Path
from typing import Optional

# v1.2.7 (LQ16): the shell is resolved once and named explicitly, never switched silently.
#
# Windows PowerShell 5.1 turns every stderr line of a native program into an error record when stderr is
# redirected (``2>&1``) and then ends ``-Command`` with exit code 1 although the program returned 0 (proven in
# qualification run q20261212-171223-2e8674, Q04: 70 failed test runs whose tests passed). PowerShell 7 does not
# do that, so it is preferred. Only the regular (non-packaged) installation is used: the Store/MSIX pwsh runs in
# its own job and escapes REAPER's process containment.
ENV_SHELL = "REAPER_SHELL"


def _pwsh7_candidates() -> list[Path]:
    roots = [os.environ.get("ProgramFiles"), os.environ.get("ProgramW6432"), r"C:\Program Files"]
    return [Path(root) / "PowerShell" / "7" / "pwsh.exe" for root in dict.fromkeys(r for r in roots if r)]


def resolve_shell() -> dict:
    """The shell the ``shell`` tool runs: ``path``, ``family`` (pwsh, powershell or sh) and a readable ``name``.

    Order on Windows: an explicit ``REAPER_SHELL`` (path to pwsh.exe or powershell.exe; used as given, no fallback
    when it is missing), the regular PowerShell 7 installation, Windows PowerShell 5.1."""
    if os.name != "nt":
        return {"path": "/bin/sh", "family": "sh", "name": "POSIX /bin/sh", "source": "default"}
    explicit = os.environ.get(ENV_SHELL, "").strip()
    if explicit:
        path, source = Path(explicit), ENV_SHELL
    else:
        path = next((p for p in _pwsh7_candidates() if p.is_file()), None)
        source = "PowerShell 7 installation"
        if path is None:
            system = os.environ.get("SystemRoot", r"C:\Windows")
            path, source = Path(system) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe", "fallback"
    family = "pwsh" if path.name.lower() == "pwsh.exe" else "powershell"
    name = "PowerShell 7" if family == "pwsh" else "Windows PowerShell 5.1"
    return {"path": str(path), "family": family, "name": name, "source": source, "exists": path.is_file()}


def shell_argv(command: str, shell: dict | None = None) -> list[str]:
    """Process arguments for one command. PowerShell's own ``-Command`` exit code is only 0 or 1; the epilogue passes
    the last native program's exit code through, so a failing native test runner keeps its real code (LQ16)."""
    shell = shell or resolve_shell()
    if shell["family"] == "sh":
        return [shell["path"], "-c", command]
    # The command runs in a script block piped to Out-Default, so formatted object output (tables) is written before
    # the epilogue's ``exit`` (an ``exit`` right after the command would drop it). Plain text output, no ANSI colours.
    prologue = "$global:LASTEXITCODE = 0; $global:__reaperOk = $false"
    if shell["family"] == "pwsh":
        prologue += "; $PSStyle.OutputRendering = 'PlainText'"
    script = (f"{prologue}\n& {{\n{command}\n$global:__reaperOk = $? }} | Out-Default\n"
              "if ($global:__reaperOk) { exit 0 } elseif ($LASTEXITCODE) { exit $LASTEXITCODE } else { exit 1 }")
    return [shell["path"], "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script]


def _kill_tree(proc: subprocess.Popen) -> None:
    """End the shell and every process it started (a test runner, a server); the shell alone is not enough."""
    try:
        if os.name == "nt":
            taskkill = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "taskkill.exe"
            subprocess.run([str(taskkill), "/PID", str(proc.pid), "/T", "/F"], capture_output=True, timeout=30)
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        proc.kill()
    except OSError:
        pass


def run_shell_command(
    command: str,
    cwd: Optional[str] = None,
    timeout: int = 60,
    env_override: Optional[dict] = None
) -> dict:
    """
    Execute a shell command (PowerShell, CMD, or CLI tool).

    Args:
        command: The command string to execute.
        cwd: Working directory. Defaults to current working directory.
        timeout: Timeout in seconds; on expiry the whole process tree is ended.
        env_override: Optional environment variables to override/add.

    Returns:
        Dict with 'ok', 'stdout', 'stderr', 'returncode', 'timed_out', 'shell'. 'ok' depends on the exit code
        only; output on stderr never marks a successful process as failed.
    """
    shell = resolve_shell()
    env = os.environ.copy()
    if env_override:
        env.update(env_override)
    try:
        proc = subprocess.Popen(shell_argv(command, shell), cwd=cwd, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                                errors="replace", env=env, start_new_session=os.name != "nt")
    except Exception as exc:
        return {"ok": False, "returncode": -1, "stdout": "", "stderr": str(exc), "timed_out": False,
                "shell": shell["name"]}
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        try:
            stdout, stderr = proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            stdout, stderr = "", ""
        note = f"Command timed out after {timeout} seconds; the process tree was terminated"
        return {"ok": False, "returncode": -1, "stdout": stdout or "",
                "stderr": ((stderr or "") + ("\n" if stderr else "") + note), "timed_out": True,
                "shell": shell["name"]}
    return {
        "ok": proc.returncode == 0,
        "returncode": proc.returncode,
        "stdout": stdout,
        "stderr": stderr,
        "timed_out": False,
        "shell": shell["name"],
    }


def find_python_executables() -> list[str]:
    """Return the active interpreter and Python launchers resolvable on PATH."""
    candidates = {str(Path(sys.executable).resolve())}
    names = ("python.exe", "python", "py.exe", "py") if os.name == "nt" else ("python3", "python")
    for name in names:
        if executable := shutil.which(name):
            candidates.add(str(Path(executable).resolve()))
    return sorted(candidates, key=str.casefold)

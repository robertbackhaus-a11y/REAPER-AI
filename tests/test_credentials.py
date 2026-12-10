# Copyright (c) 2026 Robert Backhaus

"""Provider credentials stay out of child processes and out of provider error text."""

import isolated_data  # noqa: F401  -- before reaper_ai: isolated REAPER_DATA_DIR
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
OPENAI = "sk-dummy-openai-0123456789"
ANTHROPIC = "sk-ant-dummy-0123456789"

# Runs in a fresh interpreter whose environment holds both dummy keys, like a started API.
PROBE = r'''
import json, os, subprocess, sys
from reaper_ai import api, engine, mcp_client, providers, system_tools

names = providers.CREDENTIAL_ENV_VARS
report = {"api_environment": [name for name in names if name in os.environ]}
code = "import os; print(','.join(n for n in %r if n in os.environ))" % (names,)
# Git and the other tool processes inherit the environment like this plain child does.
report["inherited"] = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True).stdout.strip()
command = "$env:OPENAI_API_KEY + '|' + $env:ANTHROPIC_API_KEY" if os.name == "nt" else 'echo "$OPENAI_API_KEY|$ANTHROPIC_API_KEY"'
report["shell"] = system_tools.run_shell_command(command)["stdout"].strip()

# A stdio "MCP server" that only records its environment; the handshake then fails.
record = sys.argv[1]
server = {"command": sys.executable, "timeout": 20, "env": {"PROBE_CONFIGURED": "1"},
          "args": ["-c", "import json, os, sys; json.dump(sorted(os.environ), open(sys.argv[1], 'w'))", record]}
try:
    mcp_client._run_client(server, lambda errlog: mcp_client._list_server_tools("probe", server, errlog))
except mcp_client.MCPClientError:
    pass
mcp_names = json.load(open(record))
report["mcp"] = [name for name in names if name in mcp_names]
report["mcp_configured_env"] = "PROBE_CONFIGURED" in mcp_names

report["ollama_run"] = [name for name in names if name in api._engine_environment("ollama", None, "m", {})]

class KeyProvider(providers.OllamaProvider):
    provider_id = "key-provider"
    credential_env = "OPENAI_API_KEY"

providers._PROVIDERS[KeyProvider.provider_id] = KeyProvider
env = api._engine_environment(KeyProvider.provider_id, None, "m", {})
report["key_provider_run"] = [name for name in names if name in env]
report["key_value_kept"] = env.get("OPENAI_API_KEY") == providers.credential("OPENAI_API_KEY")
error = providers.ProviderError("key-provider", "http",
                                "HTTP 401: Incorrect API key provided: " + providers.credential("OPENAI_API_KEY")
                                + " Authorization: Bearer abcdefghijkl")
report["error"] = str(error)
print(json.dumps(report))
'''


class CredentialInheritanceTests(unittest.TestCase):
    def test_child_processes_receive_no_provider_credentials(self):
        with tempfile.TemporaryDirectory(dir=isolated_data.DATA_DIR) as data_dir:
            env = {**os.environ, "REAPER_DATA_DIR": data_dir, "PYTHONPATH": str(SRC),
                   "OPENAI_API_KEY": OPENAI, "ANTHROPIC_API_KEY": ANTHROPIC}
            proc = subprocess.run([sys.executable, "-c", PROBE, str(Path(data_dir) / "mcp-env.json")],
                                  capture_output=True, text=True, env=env, timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertEqual(report["api_environment"], [])
        self.assertEqual(report["inherited"], "")
        self.assertEqual(report["shell"], "|")
        self.assertEqual(report["mcp"], [])
        self.assertTrue(report["mcp_configured_env"])
        self.assertEqual(report["ollama_run"], [])
        # Only the run's own provider receives its own credential.
        self.assertEqual(report["key_provider_run"], ["OPENAI_API_KEY"])
        self.assertTrue(report["key_value_kept"])
        self.assertNotIn(OPENAI, report["error"])
        self.assertNotIn("abcdefghijkl", report["error"])
        self.assertIn("[REDACTED]", report["error"])


if __name__ == "__main__":
    unittest.main()

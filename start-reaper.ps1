<#
.SYNOPSIS
    Startet REAPER-AI (uvicorn) aus dem Ordner, in dem dieses Skript liegt.

.DESCRIPTION
    Ollama is optional: if it is not reachable, REAPER-AI still starts (for projects that use
    OpenAI or Anthropic) and only prints a warning. The Ollama endpoint used by runs is, in this
    order: a project's own endpoint, the endpoint saved under Settings > Model providers, then
    REAPER_OLLAMA_URL (set by -OllamaUrl), then http://127.0.0.1:11434.

.EXAMPLE
    .\start-reaper.ps1
    .\start-reaper.ps1 -Model "qwen3.8-q5:latest" -Port 8080 -NoBrowser
    .\start-reaper.ps1 -OllamaUrl "http://gpu-box:11434"
#>
[CmdletBinding()]
param(
    [string]$Model = $(if ($env:REAPER_MODEL) { $env:REAPER_MODEL } else { "qwen3.8-q5:latest" }),
    [string]$ListenHost = "127.0.0.1",
    [int]$Port = 8000,
    [string]$OllamaUrl = $(if ($env:REAPER_OLLAMA_URL) { $env:REAPER_OLLAMA_URL } else { "http://127.0.0.1:11434" }),
    [switch]$NoBrowser
)

$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
Set-Location -LiteralPath $root

function Fail([string]$msg) {
    Write-Host ""
    Write-Host "FEHLER: $msg" -ForegroundColor Red
    exit 1
}

Write-Host "REAPER-AI Start" -ForegroundColor Cyan
Write-Host "  Ordner : $root"

# 1) Virtuelle Umgebung pruefen
$python = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $python)) {
    Fail ".venv nicht gefunden ($python). Einrichten mit:`n  py -3.12 -m venv .venv`n  .\.venv\Scripts\python.exe -m pip install -e ."
}
$ErrorActionPreference = "Continue"
& $python -c "import uvicorn, reaper_ai" 2>$null
$ErrorActionPreference = "Stop"
if ($LASTEXITCODE -ne 0) {
    Fail "uvicorn oder reaper_ai fehlt in .venv. Installieren mit:`n  .\.venv\Scripts\python.exe -m pip install -e ."
}

# 2) Ollama pruefen (optional: ohne Ollama startet REAPER-AI fuer Cloud-Provider trotzdem)
$ollamaBase = $OllamaUrl.TrimEnd("/")
Write-Host "  Ollama : $ollamaBase"
try {
    $tags = Invoke-RestMethod -Uri "$ollamaBase/api/tags" -TimeoutSec 5
    $names = @($tags.models | ForEach-Object { $_.name })
    if ($names -notcontains $Model) {
        Write-Host "  WARNUNG: Modell '$Model' ist in Ollama nicht installiert (ollama pull $Model)." -ForegroundColor Yellow
    }
} catch {
    Write-Host "  HINWEIS: Ollama ist unter $ollamaBase nicht erreichbar. REAPER-AI startet trotzdem;" -ForegroundColor Yellow
    Write-Host "           Projekte mit OpenAI oder Anthropic sind nutzbar, Ollama-Projekte erst nach 'ollama serve'." -ForegroundColor Yellow
    Write-Host "           (Ein unter Einstellungen > Modell-Provider gespeicherter Endpoint hat Vorrang.)" -ForegroundColor Yellow
}

# 3) Port pruefen
$inUse = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if ($inUse) {
    Fail "Port $Port ist bereits belegt (laeuft REAPER-AI schon?). Anderen Port waehlen mit -Port."
}

# 4) Umgebung setzen
$env:REAPER_MODEL = $Model
# Only an explicit -OllamaUrl (or an existing REAPER_OLLAMA_URL) becomes the environment default,
# so an endpoint saved in the GUI is not shadowed by the built-in default.
if ($PSBoundParameters.ContainsKey("OllamaUrl") -or $env:REAPER_OLLAMA_URL) {
    $env:REAPER_OLLAMA_URL = $ollamaBase
}
$url = "http://${ListenHost}:$Port/"
Write-Host "  Modell : $Model"
Write-Host "  URL    : $url"
Write-Host ""

# 5) Browser oeffnen, sobald der Server antwortet (im Hintergrund)
if (-not $NoBrowser) {
    Start-Job -ArgumentList $url -ScriptBlock {
        param($u)
        for ($i = 0; $i -lt 60; $i++) {
            try { Invoke-WebRequest -Uri $u -UseBasicParsing -TimeoutSec 2 | Out-Null; Start-Process $u; return } catch { Start-Sleep -Seconds 1 }
        }
    } | Out-Null
}

# 6) Server starten (Strg+C beendet)
& $python -m uvicorn reaper_ai.api:app --host $ListenHost --port $Port
exit $LASTEXITCODE

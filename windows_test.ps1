# Isolated launcher test on a disposable Windows runner, without user secrets.
$ErrorActionPreference = 'Stop'
$env:LOCALAPPDATA = Join-Path ([System.IO.Path]::GetTempPath()) ([guid]::NewGuid().ToString())
$work = New-Item -ItemType Directory -Path $env:LOCALAPPDATA
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'start-worker.ps1') -Destination $work.FullName
$env:TEST_SECRET = [guid]::NewGuid().ToString('N')
function Read-Host {
    param([string]$Prompt, [switch]$AsSecureString)
    if (-not $AsSecureString) { throw 'Expected hidden prompt' }
    return ConvertTo-SecureString -String $env:TEST_SECRET -AsPlainText -Force
}
# Stand in for the long-lived process. Real HTTP transport is tested separately.
@'
import os, requests
assert os.environ["PERSONALAI_WORKER_TOKEN"] == os.environ["TEST_SECRET"]
assert os.environ["PERSONALAI_URL"] == "https://test.invalid"
assert os.environ["PERSONALAI_MODEL"] == "qwen2.5:7b"
print("Launcher environment verified")
'@ | Set-Content -LiteralPath (Join-Path $work.FullName 'worker.py') -Encoding ASCII
$launcher = Join-Path $work.FullName 'start-worker.ps1'
& $launcher -Configure -Server https://test.invalid
if ($env:PERSONALAI_WORKER_TOKEN) { throw 'Token left in environment' }
$xml = Get-Content -Raw -LiteralPath (Join-Path $work.FullName 'PersonalAI\worker.xml')
if ($xml.Contains($env:TEST_SECRET)) { throw 'Unprotected token' }
& $launcher
if ($env:PERSONALAI_WORKER_TOKEN) { throw 'Token left in environment' }

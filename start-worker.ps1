[CmdletBinding()]
param(
    [string]$Server,
    [string]$Model = 'qwen2.5:7b',
    [switch]$Configure,
    [switch]$AutoStart,
    [switch]$RemoveAutoStart
)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$config = Join-Path $env:LOCALAPPDATA 'PersonalAI'
$file = Join-Path $config 'worker.xml'
$link = Join-Path ([Environment]::GetFolderPath('Startup')) 'PersonalAI Worker.lnk'
$runtime = Join-Path $config 'venv\Scripts\python.exe'
if ($RemoveAutoStart) {
    if (Test-Path -LiteralPath $link) { Remove-Item -LiteralPath $link }
    return
}
if ($Configure) {
    if (-not $Server -or $Server -notmatch '^https://[^/]+/?$|^http://(127\.0\.0\.1|localhost)(:\d+)?/?$') {
        throw 'Supply -Server https://your-trusted-host'
    }
    if (-not (Test-Path -LiteralPath $config)) {
        New-Item -ItemType Directory -Path $config | Out-Null
    }
    if (-not (Test-Path -LiteralPath $runtime)) {
        if (Get-Command py.exe -ErrorAction SilentlyContinue) {
            & py.exe -3 -m venv (Join-Path $config 'venv')
        } else {
            & python.exe -m venv (Join-Path $config 'venv')
        }
        if ($LASTEXITCODE -ne 0) { throw 'Install Python 3.11+ with py launcher' }
    }
    & $runtime -m pip install 'requests>=2.32,<3'
    if ($LASTEXITCODE -ne 0) { throw 'Cannot install requests' }
    $secret = Read-Host 'Worker token (not the browser token)' -AsSecureString
    [PSCustomObject]@{ Server=$Server; Model=$Model; Token=$secret } | Export-Clixml -LiteralPath $file
}
if (-not (Test-Path -LiteralPath $file)) { throw 'Run with -Configure -Server https://your-trusted-host first' }
if ($AutoStart) {
    $shell = New-Object -ComObject WScript.Shell
    $shortcut = $shell.CreateShortcut($link)
    $shortcut.TargetPath = (Get-Command powershell.exe).Source
    $shortcut.Arguments = '-NoProfile -WindowStyle Hidden -File "' + $PSCommandPath + '"'
    $shortcut.WorkingDirectory = $PSScriptRoot
    $shortcut.Save()
}
$settings = Import-Clixml -LiteralPath $file
$mutex = [System.Threading.Mutex]::new($false, 'Local\PersonalAIWorker')
if (-not $mutex.WaitOne(0)) { throw 'Worker already running' }
try {
    $env:PERSONALAI_URL = $settings.Server
    $env:PERSONALAI_MODEL = $settings.Model
    $env:PERSONALAI_WORKER_TOKEN = [System.Net.NetworkCredential]::new('', $settings.Token).Password
    & $runtime (Join-Path $PSScriptRoot 'worker.py')
    if ($LASTEXITCODE -ne 0) { throw 'Worker exited with an error' }
} finally {
    Remove-Item -LiteralPath Env:PERSONALAI_WORKER_TOKEN -ErrorAction SilentlyContinue
    $mutex.ReleaseMutex()
    $mutex.Dispose()
}

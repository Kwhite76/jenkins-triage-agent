<#
.SYNOPSIS
    First-time setup on a Windows PC. Safe to run again at any time.

.DESCRIPTION
    Layer: Evals and tests.

    Works through four steps and stops with a plain message if one fails:

      1. Check that Docker Desktop is running, and open it if it is not.
      2. Build the container that holds Python and Claude Code.
      3. Run every test. This is free and needs no login.
      4. Save your Claude login and triage one recorded failure with it.
         This uses your Claude plan or API credit.

    Nothing is installed on the PC outside Docker, and no Jenkins is touched.
    Your login is saved in %LOCALAPPDATA%\jenkins-triage\login.env, outside the
    repo, so it can't be committed and the agent can't read the file.

.PARAMETER Cases
    Which recorded failures to triage in step 4, such as 01 or 01,11. Use all for every one.

.PARAMETER TestsOnly
    Stop after step 3.

.PARAMETER SkipTests
    Skip step 3, if the tests already passed.

.PARAMETER NewLogin
    Ask for the Claude login again, replacing the saved one.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File local\setup.ps1
#>
param(
    [string[]]$Cases = @('01'),
    [switch]$TestsOnly,
    [switch]$SkipTests,
    [switch]$NewLogin
)

$ErrorActionPreference = 'Stop'
# The repo, one folder up from this script.
$Repo = Split-Path -Parent $PSScriptRoot
# The name of the container image.
$Image = 'jenkins-triage-local'
# Where the Claude login is kept.
$EnvFile = Join-Path $env:LOCALAPPDATA 'jenkins-triage\login.env'

function Write-Step {
    <#
    .SYNOPSIS
        Print a step heading.
    .PARAMETER Text
        The heading.
    #>
    param([string]$Text)
    Write-Host ''
    Write-Host "== $Text" -ForegroundColor Cyan
}

function Stop-Setup {
    <#
    .SYNOPSIS
        Print what went wrong and end the script with exit code 1.
    .PARAMETER Text
        What went wrong and what to do about it.
    #>
    param([string]$Text)
    Write-Host ''
    Write-Host "STOPPED: $Text" -ForegroundColor Red
    exit 1
}

function Get-DockerOs {
    <#
    .SYNOPSIS
        Ask Docker which kind of containers it runs.
    .OUTPUTS
        linux or windows, or empty text if Docker does not answer.
    #>
    # Windows PowerShell turns Docker's messages into errors unless they are let through.
    $ErrorActionPreference = 'Continue'
    $os = docker info --format '{{.OSType}}' 2>$null
    if ($LASTEXITCODE -ne 0) { return '' }
    return "$os".Trim()
}

function Start-DockerDesktop {
    <#
    .SYNOPSIS
        Open Docker Desktop and wait up to three minutes for it to answer.
    #>
    $app = Join-Path $env:ProgramFiles 'Docker\Docker\Docker Desktop.exe'
    if (-not (Test-Path $app)) { return }
    Write-Host 'Docker is not answering, so Docker Desktop is being opened.'
    Write-Host 'If its window asks you something, such as accepting its terms, answer it there.'
    Start-Process -FilePath $app
    $deadline = (Get-Date).AddMinutes(3)
    while ((Get-Date) -lt $deadline -and -not (Get-DockerOs)) {
        Write-Host '.' -NoNewline
        Start-Sleep -Seconds 3
    }
    Write-Host ''
}

function Show-DockerProblem {
    <#
    .SYNOPSIS
        Print Docker's own explanation of why it does not answer.
    #>
    $ErrorActionPreference = 'Continue'
    Write-Host 'Docker says:'
    docker version 2>&1 | ForEach-Object { Write-Host "  $_" }
}

function Read-ClipboardSecret {
    <#
    .SYNOPSIS
        Read a Claude login from the clipboard, so a token that wraps stays whole.
    .DESCRIPTION
        A typed prompt ends at the first line break, which cuts a wrapped token short.
        The login is never shown, and the clipboard is overwritten afterwards.
    .PARAMETER Prefix
        How the login must start.
    .OUTPUTS
        The login. The script stops after three failed tries.
    #>
    param([string]$Prefix)
    foreach ($try in 1..3) {
        $null = Read-Host -Prompt 'Copy it now. Then press Enter here, without pasting'
        $text = "$(Get-Clipboard -Raw)" -replace '\s', ''
        if ($text -notmatch "^${Prefix}[\w-]+\z") {
            Write-Host "The clipboard does not hold just a login that starts with $Prefix. Copy only the token." -ForegroundColor Yellow
        }
        elseif ($text.Length -lt 90) {
            Write-Host "That is only $($text.Length) characters, so part of it is missing. Copy every line of it." -ForegroundColor Yellow
        }
        else {
            Set-Clipboard -Value ' '
            Write-Host "Got all $($text.Length) characters. The clipboard was cleared."
            return $text
        }
    }
    Stop-Setup 'No login was saved. Run this script again with -NewLogin.'
}

function Save-Login {
    <#
    .SYNOPSIS
        Ask how to log in to Claude and save the answer in $EnvFile.
    #>
    Write-Host 'How should the agent log in to Claude?'
    Write-Host '  1  Claude subscription: sign in now and get a token'
    Write-Host '  2  Claude subscription: I already have a token from "claude setup-token"'
    Write-Host '  3  API key from the Claude Console'
    $choice = (Read-Host -Prompt 'Type 1, 2 or 3').Trim()
    if ($choice -notin '1', '2', '3') { Stop-Setup 'Please run this script again and type 1, 2 or 3.' }
    if ($choice -eq '1') {
        Write-Host ''
        Write-Host 'Claude Code now shows a link. Open it, sign in, and paste the code back here.'
        Write-Host 'It then prints a long token that starts with sk-ant-oat. That token is what you copy next.'
        Write-Host ''
        docker run --rm -it $Image claude setup-token
        if ($LASTEXITCODE -ne 0) { Stop-Setup 'The Claude sign-in did not finish. Run this script again.' }
    }
    if ($choice -eq '3') {
        $name = 'ANTHROPIC_API_KEY'
        $value = Read-ClipboardSecret 'sk-ant-api'
    }
    else {
        $name = 'CLAUDE_CODE_OAUTH_TOKEN'
        $value = Read-ClipboardSecret 'sk-ant-oat'
    }
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $EnvFile) | Out-Null
    Set-Content -Path $EnvFile -Value "$name=$value" -Encoding Ascii
    Write-Host "Saved in $EnvFile"
}

function Invoke-InContainer {
    <#
    .SYNOPSIS
        Run a command in the container, with the repo mounted at /repo.
    .PARAMETER DockerOptions
        Extra options for docker run.
    .PARAMETER Command
        The command and its arguments.
    #>
    param([string[]]$DockerOptions = @(), [string[]]$Command)
    docker run --rm --init --mount "type=bind,source=$Repo,target=/repo" @DockerOptions $Image @Command
}

Write-Step '1 of 4: Docker'
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    Stop-Setup 'Docker was not found. Install Docker Desktop, then open a new PowerShell window.'
}
if (-not (Get-DockerOs)) { Start-DockerDesktop }
$os = Get-DockerOs
if (-not $os) {
    Show-DockerProblem
    Stop-Setup 'Docker still does not answer. Look at the Docker Desktop window, then run this script again.'
}
if ($os -ne 'linux') {
    Stop-Setup 'Docker is set to Windows containers. Right-click the Docker icon by the clock, choose "Switch to Linux containers", then run this script again.'
}
Write-Host 'Docker is running.'

Write-Step '2 of 4: Build the container (a few minutes the first time)'
$settings = Get-Content -Raw -Path (Join-Path $Repo 'config\triage.json') | ConvertFrom-Json
docker build --build-arg "CLAUDE_VERSION=$($settings.claude.version)" --file (Join-Path $PSScriptRoot 'Dockerfile') --tag $Image $Repo
if ($LASTEXITCODE -ne 0) { Stop-Setup 'The container did not build. The lines above say why.' }

Write-Step '3 of 4: Run every test (about two minutes, free)'
if ($SkipTests) {
    Write-Host 'Skipped.'
}
else {
    Invoke-InContainer -Command @('python', '-m', 'pytest', '-q', '-p', 'no:cacheprovider')
    if ($LASTEXITCODE -ne 0) { Stop-Setup 'Some tests failed. The lines above say which.' }
}
if ($TestsOnly) {
    Write-Host 'Done. Run this script again without -TestsOnly to try a real model.' -ForegroundColor Green
    exit 0
}

Write-Step '4 of 4: Triage a recorded failure with a real model'
if ($NewLogin -or -not (Test-Path $EnvFile)) { Save-Login }
# With -File, PowerShell passes 01,11 as one piece of text.
$names = @($Cases | ForEach-Object { $_ -split ',' } | ForEach-Object { $_.Trim() } | Where-Object { $_ })
if ($names -contains 'all') { $names = @() }
Invoke-InContainer -DockerOptions @('--env-file', $EnvFile) -Command (@('python', '-m', 'evals.run_evals') + $names)
if ($LASTEXITCODE -ne 0) { Stop-Setup 'Not every case was scored. The table above says why. For a login problem, run this script again with -NewLogin. For a usage limit, wait until it resets and pass the cases listed as NOT SCORED to -Cases.' }

Write-Host ''
Write-Host 'Setup finished. Details are in evals\results.' -ForegroundColor Green

<#
.SYNOPSIS
    First-time setup on a Windows PC. Safe to run again at any time.

.DESCRIPTION
    Layer: Evals and tests.

    Works through four steps and stops with a plain message if one fails:

      1. Check that Docker Desktop is running.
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

.PARAMETER NewLogin
    Ask for the Claude login again, replacing the saved one.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File local\setup.ps1
#>
param(
    [string[]]$Cases = @('01'),
    [switch]$TestsOnly,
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

function Test-Docker {
    <#
    .SYNOPSIS
        Check that Docker answers and runs Linux containers.
    .OUTPUTS
        True if it does.
    #>
    # Windows PowerShell turns Docker's messages into errors unless they are let through.
    $ErrorActionPreference = 'Continue'
    $os = docker info --format '{{.OSType}}' 2>$null
    return ($LASTEXITCODE -eq 0 -and "$os".Trim() -eq 'linux')
}

function Read-Secret {
    <#
    .SYNOPSIS
        Ask for a secret without showing it.
    .PARAMETER Prompt
        What to ask.
    .OUTPUTS
        The secret, without spaces around it.
    #>
    param([string]$Prompt)
    $secure = Read-Host -Prompt $Prompt -AsSecureString
    return (New-Object System.Net.NetworkCredential('', $secure)).Password.Trim()
}

function Save-Login {
    <#
    .SYNOPSIS
        Ask how to log in to Claude and save the answer in $EnvFile.
    #>
    Write-Host 'How should the agent log in to Claude?'
    Write-Host '  1  Claude subscription (Pro, Max, Team or Enterprise)'
    Write-Host '  2  API key from the Claude Console'
    $choice = (Read-Host -Prompt 'Type 1 or 2').Trim()
    if ($choice -eq '1') {
        Write-Host ''
        Write-Host 'Claude Code now shows a link. Open it, sign in, and paste the code back here.'
        Write-Host 'It then prints a long token. Copy that token for the next question.'
        Write-Host ''
        docker run --rm -it $Image claude setup-token
        if ($LASTEXITCODE -ne 0) { Stop-Setup 'The Claude sign-in did not finish. Run this script again.' }
        $name = 'CLAUDE_CODE_OAUTH_TOKEN'
        $value = Read-Secret 'Paste the token (it stays hidden), then press Enter'
    }
    elseif ($choice -eq '2') {
        $name = 'ANTHROPIC_API_KEY'
        $value = Read-Secret 'Paste the API key (it stays hidden), then press Enter'
    }
    else {
        Stop-Setup 'Please run this script again and type 1 or 2.'
    }
    # A token copied from a narrow window can contain line breaks or spaces.
    $value = $value -replace '\s', ''
    if ($value.Length -lt 20) { Stop-Setup 'That is too short to be a login. Nothing was saved. Run this script again.' }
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
if (-not (Test-Docker)) {
    Stop-Setup 'Docker is not answering, or is set to Windows containers. Start Docker Desktop, wait until it says it is running, then run this script again.'
}
Write-Host 'Docker is running.'

Write-Step '2 of 4: Build the container (a few minutes the first time)'
$settings = Get-Content -Raw -Path (Join-Path $Repo 'config\triage.json') | ConvertFrom-Json
docker build --build-arg "CLAUDE_VERSION=$($settings.claude.version)" --file (Join-Path $PSScriptRoot 'Dockerfile') --tag $Image $Repo
if ($LASTEXITCODE -ne 0) { Stop-Setup 'The container did not build. The lines above say why.' }

Write-Step '3 of 4: Run every test (about two minutes, free)'
Invoke-InContainer -Command @('python', '-m', 'pytest', '-q', '-p', 'no:cacheprovider')
if ($LASTEXITCODE -ne 0) { Stop-Setup 'Some tests failed. The lines above say which.' }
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
if ($LASTEXITCODE -ne 0) { Stop-Setup 'The run was not clean. See the table above and the newest file in evals\results.' }

Write-Host ''
Write-Host 'Setup finished. Details are in evals\results.' -ForegroundColor Green

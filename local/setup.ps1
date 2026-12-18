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

    It also switches on the Git hook in .githooks, which refuses a push that comes
    without an OpenSpec plan. That only sets one Git option in this clone.

    Nothing is installed on the PC outside Docker, and no Jenkins is touched.
    Your login is saved in %LOCALAPPDATA%\jenkins-triage\login.env, outside the
    repo, so it can't be committed and the agent can't read the file.

.PARAMETER Cases
    Which recorded failures to triage in step 4, such as 01 or 01,11. Use all for every one,
    or due for only those whose score is out of date.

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
. (Join-Path $PSScriptRoot 'common.ps1')
# The repo, one folder up from this script.
$Repo = Split-Path -Parent $PSScriptRoot
# The name of the container image.
$Image = 'jenkins-triage-local'
# Where the Claude login is kept.
$EnvFile = Join-Path $env:LOCALAPPDATA 'jenkins-triage\login.env'

function Save-Login {
    <#
    .SYNOPSIS
        Ask for your own Claude login and save it in $EnvFile. Nothing in the repo comes with one.
    #>
    Write-Host 'How should the agent log in to Claude? It uses your own plan or API credit.'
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
        $value = Read-ClipboardSecret -Pattern '^sk-ant-api[\w-]+$' -Looks 'a login that starts with sk-ant-api' -MinLength 90
    }
    else {
        $name = 'CLAUDE_CODE_OAUTH_TOKEN'
        $value = Read-ClipboardSecret -Pattern '^sk-ant-oat[\w-]+$' -Looks 'a login that starts with sk-ant-oat' -MinLength 90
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

# Git never switches on a repo's hooks by itself. This one refuses a push without a plan.
if (Get-Command git -ErrorAction SilentlyContinue) { git -C $Repo config core.hooksPath .githooks }

Write-Step '1 of 4: Docker'
Assert-Docker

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
if ($names -contains 'due') { $names = @('--due') }
Invoke-InContainer -DockerOptions @('--env-file', $EnvFile) -Command (@('python', '-m', 'evals.run_evals') + $names)
if ($LASTEXITCODE -ne 0) { Stop-Setup 'Not every case was scored. The table above says why. For a login problem, run this script again with -NewLogin. For a usage limit, wait until it resets and use -Cases due.' }

Write-Host ''
Write-Host 'Setup finished. Scores are in README.md and evals\latest.json, details in evals\results.' -ForegroundColor Green

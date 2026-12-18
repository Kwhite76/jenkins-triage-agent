<#
.SYNOPSIS
    Functions that setup.ps1 and jenkins.ps1 share.

.DESCRIPTION
    Layer: Evals and tests. Loaded by the other two scripts. Running it alone does nothing.
#>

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
        Read a secret from the clipboard, so a value that wraps stays whole.
    .DESCRIPTION
        A typed prompt ends at the first line break, which cuts a wrapped value short.
        The secret is never shown, and the clipboard is overwritten afterwards.
    .PARAMETER Pattern
        A regular expression that the whole secret must match.
    .PARAMETER Looks
        How to describe the secret, such as "a token that starts with sk-ant-oat".
    .PARAMETER MinLength
        Shortest length that can be complete.
    .PARAMETER Optional
        Let the user type skip.
    .OUTPUTS
        The secret, or empty text if it was skipped. The script stops after three failed tries.
    #>
    param([string]$Pattern, [string]$Looks, [int]$MinLength = 1, [switch]$Optional)
    $prompt = 'Copy it now. Then press Enter here, without pasting'
    if ($Optional) { $prompt = "$prompt (or type skip)" }
    foreach ($try in 1..3) {
        $answer = "$(Read-Host -Prompt $prompt)".Trim()
        if ($Optional -and $answer -eq 'skip') { return '' }
        $text = "$(Get-Clipboard -Raw)" -replace '\s', ''
        if ($text -notmatch $Pattern) {
            Write-Host "The clipboard does not hold just $Looks. Copy only that." -ForegroundColor Yellow
        }
        elseif ($text.Length -lt $MinLength) {
            Write-Host "That is only $($text.Length) characters, so part of it is missing. Copy every line of it." -ForegroundColor Yellow
        }
        else {
            Set-Clipboard -Value ' '
            Write-Host "Got all $($text.Length) characters. The clipboard was cleared."
            return $text
        }
    }
    Stop-Setup 'Nothing was saved. Run this script again.'
}

function Assert-Docker {
    <#
    .SYNOPSIS
        Make sure Docker is ready, opening Docker Desktop if needed. Stops the script if it is not.
    #>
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
}

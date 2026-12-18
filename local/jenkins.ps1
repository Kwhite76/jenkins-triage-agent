<#
.SYNOPSIS
    Start a throwaway Jenkins and watch a real failure become a message and a fix.

.DESCRIPTION
    Layer: Jenkins.

    Run local\setup.ps1 first. Then this script works through five steps and
    stops with a plain message if one fails:

      1. Check Docker, GitHub and that your changes are committed.
      2. Create a small private demo repo on your GitHub account, once.
      3. Ask for the GitHub token, which of Slack, Discord and Teams to use, and
         whether fixes may be written and merged, once.
      4. Build and start Jenkins at http://127.0.0.1:8090, on this PC only.
      5. Run the demo: a good build, then a pull request with a bug, which is
         merged, fails the build and starts a triage. With auto-fix on, the bug
         is then fixed by another pull request, which is tested, reviewed and
         merged, and the demo is built once more.
         This uses your Claude plan or API credit, about $0.30 for the triage
         and more for a fix.

    Your other Jenkins is not touched. Secrets are kept outside the repo, in
    %LOCALAPPDATA%\jenkins-triage\secrets. Logs go to out\jenkins-local.

.PARAMETER NoDemo
    Stop after step 4.

.PARAMETER NewChannels
    Pick the platforms and enter their webhooks again.

.PARAMETER NewAutoFix
    Answer the auto-fix question again.

.PARAMETER NewSecrets
    Ask for everything again: the GitHub tokens, the platforms and auto-fix.

.PARAMETER Stop
    Stop Jenkins and keep its data.

.PARAMETER Reset
    Delete this Jenkins and its data. Your secrets and the demo repo stay.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File local\jenkins.ps1
#>
param(
    [switch]$NoDemo,
    [switch]$NewChannels,
    [switch]$NewAutoFix,
    [switch]$NewSecrets,
    [switch]$Stop,
    [switch]$Reset
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'common.ps1')
# The repo, one folder up from this script.
$Repo = Split-Path -Parent $PSScriptRoot
# The container that runs the Python part. setup.ps1 builds it.
$Image = 'jenkins-triage-local'
# The folder for everything that must stay outside the repo.
$DataDir = Join-Path $env:LOCALAPPDATA 'jenkins-triage'
# One file per secret.
$Secrets = Join-Path $DataDir 'secrets'
# The local copy of the demo repo.
$DemoDir = Join-Path $DataDir 'demo'
# The name of the demo repo on GitHub.
$DemoName = 'jenkins-triage-demo'
# The definition of the two containers.
$ComposeFile = Join-Path $PSScriptRoot 'jenkins\compose.yaml'
# Where logs are saved.
$Logs = Join-Path $Repo 'out\jenkins-local'

function Assert-Success {
    <#
    .SYNOPSIS
        Stop the script if the last program failed.
    .PARAMETER Text
        What to tell the user.
    #>
    param([string]$Text)
    if ($LASTEXITCODE -ne 0) { Stop-Setup $Text }
}

function New-Hex {
    <#
    .SYNOPSIS
        Make a random secret.
    .PARAMETER Bytes
        How many random bytes. Each becomes two characters.
    .OUTPUTS
        Hexadecimal text.
    #>
    param([int]$Bytes)
    $buffer = New-Object byte[] $Bytes
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($buffer)
    return -join ($buffer | ForEach-Object { $_.ToString('x2') })
}

function Save-Secret {
    <#
    .SYNOPSIS
        Save one secret in its own file, without a line break at the end.
    .PARAMETER Name
        File name, which is also the name used in jenkins.yaml.
    .PARAMETER Value
        The secret. It may be empty.
    #>
    param([string]$Name, [string]$Value)
    [System.IO.File]::WriteAllText((Join-Path $Secrets $Name), $Value)
}

function Test-Secret {
    <#
    .SYNOPSIS
        Check if a secret was already saved.
    .PARAMETER Name
        File name of the secret.
    .OUTPUTS
        True if its file exists.
    #>
    param([string]$Name)
    return (Test-Path (Join-Path $Secrets $Name))
}

function Initialize-DemoRepo {
    <#
    .SYNOPSIS
        Make sure the demo repo exists on GitHub, and that its main branch has the good version.
    .PARAMETER FullName
        owner/name of the demo repo.
    #>
    param([string]$FullName)
    $good = Join-Path $PSScriptRoot 'jenkins\demo-repo'
    & {
        $ErrorActionPreference = 'Continue'
        gh repo view $FullName --json name 2>$null | Out-Null
    }
    $exists = ($LASTEXITCODE -eq 0)
    if (-not $exists) {
        if (Test-Path $DemoDir) { Stop-Setup "$DemoDir is left over from an earlier demo repo. Delete that folder, then run this script again." }
        New-Item -ItemType Directory -Force -Path $DemoDir | Out-Null
        Copy-Item -Path (Join-Path $good '*') -Destination $DemoDir
        git -C $DemoDir init --quiet --initial-branch main
        git -C $DemoDir add --all
        git -C $DemoDir commit --quiet --message 'Add a tiny shop with tests'
        Assert-Success 'The demo repo could not be created on this PC.'
        gh repo create $FullName --private --source $DemoDir --remote origin --push
        Assert-Success 'The demo repo could not be created on GitHub.'
        return
    }
    if (-not (Test-Path $DemoDir)) {
        gh repo clone $FullName $DemoDir
        Assert-Success 'The demo repo could not be downloaded.'
    }
    git -C $DemoDir checkout --quiet main
    git -C $DemoDir pull --quiet --ff-only
    Assert-Success "The demo repo in $DemoDir could not be updated."
    Copy-Item -Path (Join-Path $good '*') -Destination $DemoDir -Force
    if (git -C $DemoDir status --porcelain) {
        git -C $DemoDir commit --quiet --all --message 'Restore the empty cart check'
        git -C $DemoDir push --quiet
        Assert-Success 'The fix could not be pushed to the demo repo.'
    }
}

function Publish-DemoBug {
    <#
    .SYNOPSIS
        Open a pull request with the bug and merge it, as a teammate would.
    .PARAMETER FullName
        owner/name of the demo repo.
    #>
    param([string]$FullName)
    $branch = 'simplify-total-' + (Get-Date -Format 'yyyyMMdd-HHmmss')
    git -C $DemoDir checkout --quiet -b $branch
    Copy-Item -Path (Join-Path $PSScriptRoot 'jenkins\demo-bug\*') -Destination $DemoDir -Force
    git -C $DemoDir commit --quiet --all --message 'Simplify total'
    git -C $DemoDir push --quiet --set-upstream origin $branch
    Assert-Success 'The branch with the bug could not be pushed.'
    gh pr create --repo $FullName --base main --head $branch --title 'Simplify total' --body 'Removes a check that looked unnecessary.'
    Assert-Success 'The pull request could not be opened.'
    gh pr merge $branch --repo $FullName --squash
    Assert-Success 'The pull request could not be merged.'
    git -C $DemoDir checkout --quiet main
    git -C $DemoDir pull --quiet --ff-only
}

function Request-Channel {
    <#
    .SYNOPSIS
        Ask if a platform should be used and, if so, for its webhook.
    .DESCRIPTION
        An empty file means the answer was no. The answer is kept for next time.
    .PARAMETER Name
        File name of its secret.
    .PARAMETER Title
        The platform's name.
    .PARAMETER Help
        How to make the webhook, one line each.
    .PARAMETER Pattern
        A regular expression that the webhook must match.
    #>
    param([string]$Name, [string]$Title, [string[]]$Help, [string]$Pattern)
    if ((Test-Secret $Name) -and -not ($NewSecrets -or $NewChannels)) { return }
    Write-Host ''
    if ("$(Read-Host -Prompt "Send messages to ${Title}? (y/n)")".Trim() -notmatch '^(y|yes)$') {
        Save-Secret $Name ''
        return
    }
    $Help | ForEach-Object { Write-Host "  $_" }
    Save-Secret $Name (Read-ClipboardSecret -Pattern $Pattern -Looks "a $Title webhook URL")
}

function Get-ChosenTargets {
    <#
    .SYNOPSIS
        List the targets in config\triage.json whose platform was picked.
    .OUTPUTS
        Names such as slack-ci and discord-ci.
    #>
    foreach ($target in $settings.notify.default) {
        $type = $settings.notify.targets.$target.type
        $file = Join-Path $Secrets ($type.ToUpper() + '_WEBHOOK')
        if ((Test-Path $file) -and (Get-Item $file).Length -gt 0) { $target }
    }
}

function Request-AutoFix {
    <#
    .SYNOPSIS
        Ask if fixes may be written and merged in the demo repo and, if so, for a token that can write.
    .PARAMETER FullName
        owner/name of the demo repo.
    #>
    param([string]$FullName)
    if ((Test-Secret 'AUTOFIX') -and -not ($NewSecrets -or $NewAutoFix)) { return }
    if (@($settings.autofix.repos) -notcontains $FullName) {
        Write-Host "Auto-fix is off, because $FullName is not in config\triage.json."
        Write-Host 'To use it, put that name under autofix.repos and autofix.test_jobs, commit, and add -NewAutoFix.'
        Save-Secret 'GITHUB_WRITE_TOKEN' ''
        Save-Secret 'AUTOFIX' 'false'
        return
    }
    Write-Host ''
    Write-Host "AUTO-FIX: after a failure, Claude can open a pull request in $FullName." -ForegroundColor Cyan
    Write-Host 'Jenkins runs the tests on it, and a second agent reviews it. If both are happy, it is merged at once.'
    if ("$(Read-Host -Prompt 'Use auto-fix in the demo repo? (y/n)')".Trim() -notmatch '^(y|yes)$') {
        Save-Secret 'GITHUB_WRITE_TOKEN' ''
        Save-Secret 'AUTOFIX' 'false'
        return
    }
    Write-Host '  This needs a second token, which can write to the demo repo. No agent ever gets it.'
    Write-Host '  1. Open https://github.com/settings/personal-access-tokens/new'
    Write-Host "  2. Repository access: Only select repositories, then only $FullName"
    Write-Host '  3. Permissions: Contents = Read and write, Pull requests = Read and write'
    Write-Host '  4. Press Generate token and copy it.'
    Save-Secret 'GITHUB_WRITE_TOKEN' (Read-ClipboardSecret -Pattern '^github_pat_\w+$' -Looks 'a token that starts with github_pat_' -MinLength 80)
    Save-Secret 'AUTOFIX' 'true'
}

function Request-Secrets {
    <#
    .SYNOPSIS
        Ask for the GitHub tokens, which platforms to use and their webhooks, and save them.
    .PARAMETER FullName
        owner/name of the demo repo.
    #>
    param([string]$FullName)
    if ($NewSecrets -or -not (Test-Secret 'GITHUB_TOKEN')) {
        Write-Host ''
        Write-Host 'GITHUB: make a token that can only read the demo repo.' -ForegroundColor Cyan
        Write-Host '  1. Open https://github.com/settings/personal-access-tokens/new'
        Write-Host "  2. Repository access: Only select repositories, then $FullName"
        Write-Host '  3. Permissions: Contents = Read-only, Pull requests = Read-only'
        Write-Host '  4. Press Generate token and copy it.'
        Save-Secret 'GITHUB_TOKEN' (Read-ClipboardSecret -Pattern '^github_pat_\w+$' -Looks 'a token that starts with github_pat_' -MinLength 80)
    }
    Request-Channel -Name 'SLACK_WEBHOOK' -Title 'Slack' -Pattern '^https://hooks\.slack\.com/services/\w+/\w+/\w+$' -Help @(
        '1. Open https://api.slack.com/apps and press Create New App. Pick your workspace.',
        '2. Incoming Webhooks: switch on Activate Incoming Webhooks.',
        '3. Add New Webhook to Workspace, pick a test channel, then copy the Webhook URL.')
    Request-Channel -Name 'DISCORD_WEBHOOK' -Title 'Discord' -Pattern '^https://(\w+\.)?discord(app)?\.com/api/webhooks/\d+/[\w-]+$' -Help @(
        'Test channel settings, Integrations, Webhooks, New Webhook, Copy Webhook URL.')
    Request-Channel -Name 'TEAMS_WEBHOOK' -Title 'Teams (needs a work or school account)' -Pattern '^https://[\w.-]+(:\d+)?/\S*workflows/\S+$' -Help @(
        'The ... next to a test channel, Workflows, then the template that posts to a',
        'channel when a webhook request is received. Copy the URL it gives you.')
    $chosen = @(Get-ChosenTargets)
    if ($chosen.Count -eq 0) { Stop-Setup 'No platform was picked. Run this script again with -NewChannels and pick at least one.' }
    Save-Secret 'TARGETS' ($chosen -join ',')
    Write-Host "Messages go to: $($chosen -join ', '). To change this, use -NewChannels."
    Request-AutoFix $FullName
    Write-Host "Auto-fix: $(Get-Content -Raw -Path (Join-Path $Secrets 'AUTOFIX')). To change this, use -NewAutoFix."
}

function Save-GeneratedSecrets {
    <#
    .SYNOPSIS
        Make the passwords and tokens of this Jenkins, and copy the Claude login.
    .PARAMETER FullName
        owner/name of the demo repo.
    #>
    param([string]$FullName)
    foreach ($name in 'ADMIN_PASSWORD', 'READER_PASSWORD') {
        if (-not (Test-Secret $name)) { Save-Secret $name (New-Hex 12) }
    }
    foreach ($name in 'ADMIN_API_TOKEN', 'READER_API_TOKEN') {
        # Jenkins wants its own tokens to start with 11.
        if (-not (Test-Secret $name)) { Save-Secret $name ('11' + (New-Hex 16)) }
    }
    $login = (Get-Content -Raw -Path (Join-Path $DataDir 'login.env')).Trim() -split '=', 2
    Save-Secret 'CLAUDE_AUTH' $login[0]
    Save-Secret 'CLAUDE_LOGIN' $login[1]
    Save-Secret 'DEMO_REPO' $FullName
}

function Invoke-Compose {
    <#
    .SYNOPSIS
        Run docker compose for the throwaway Jenkins.
    .PARAMETER Command
        The compose command and its arguments.
    #>
    param([string[]]$Command)
    docker compose --file $ComposeFile @Command
}

function Save-ContainerLogs {
    <#
    .SYNOPSIS
        Save what both containers printed, to find out what went wrong.
    #>
    New-Item -ItemType Directory -Force -Path $Logs | Out-Null
    $ErrorActionPreference = 'Continue'
    foreach ($name in 'triage-jenkins', 'triage-agent') {
        docker logs $name 2>&1 | ForEach-Object { "$_" } | Set-Content -Path (Join-Path $Logs "$name.log") -Encoding UTF8
    }
}

function Invoke-Demo {
    <#
    .SYNOPSIS
        Run one half of the demo in the Python container, on Jenkins' own network.
    .PARAMETER Expect
        How the demo build should end: SUCCESS or FAILURE.
    #>
    param([string]$Expect)
    docker run --rm --init --network container:triage-jenkins --mount "type=bind,source=$Repo,target=/repo" --mount "type=bind,source=$Secrets,target=/run/secrets,readonly" $Image python -m local.jenkins.demo --expect $Expect
    if ($LASTEXITCODE -ne 0) {
        Save-ContainerLogs
        Stop-Setup "The demo did not go as planned. The line with PROBLEM says why. Logs are in $Logs"
    }
}

# Compose needs these for every command, even to stop.
$settings = Get-Content -Raw -Path (Join-Path $Repo 'config\triage.json') | ConvertFrom-Json
$env:CLAUDE_VERSION = $settings.claude.version
$env:TRIAGE_REPO = $Repo
$env:TRIAGE_SECRETS = $Secrets
$env:TRIAGE_BRANCH = "$(git -C $Repo rev-parse --abbrev-ref HEAD)".Trim()

if ($Stop -or $Reset) {
    Assert-Docker
    if ($Reset) { Invoke-Compose -Command @('down', '--volumes') } else { Invoke-Compose -Command @('stop') }
    Assert-Success 'Docker could not stop it. The lines above say why.'
    exit 0
}

Write-Step '1 of 5: Check what is needed'
Assert-Docker
if (-not (Test-Path (Join-Path $DataDir 'login.env'))) { Stop-Setup 'There is no Claude login yet. Run local\setup.ps1 first.' }
if (-not (docker images --quiet $Image)) { Stop-Setup 'The Python container is missing. Run local\setup.ps1 first.' }
if (git -C $Repo status --porcelain) { Stop-Setup 'Some changes are not committed. Jenkins only sees commits, so commit them first.' }
$owner = "$(gh api user --jq .login)".Trim()
Assert-Success 'The GitHub CLI is not signed in. Run: gh auth login'
$demo = "$owner/$DemoName"
Write-Host "GitHub account: $owner. Branch: $env:TRIAGE_BRANCH."

Write-Step "2 of 5: The demo repo, $demo (private)"
Initialize-DemoRepo $demo
Write-Host 'Its main branch has the good version.'

Write-Step '3 of 5: Secrets'
New-Item -ItemType Directory -Force -Path $Secrets | Out-Null
Request-Secrets $demo
Save-GeneratedSecrets $demo
Write-Host "Saved in $Secrets"

Write-Step '4 of 5: Start Jenkins (several minutes the first time)'
Invoke-Compose -Command @('up', '--detach', '--build', '--force-recreate', '--wait', '--wait-timeout', '600')
if ($LASTEXITCODE -ne 0) {
    Save-ContainerLogs
    Stop-Setup "Jenkins did not start. Logs are in $Logs"
}
Write-Host 'Jenkins is at http://127.0.0.1:8090. Sign in as admin.' -ForegroundColor Green
Write-Host "The password is in $(Join-Path $Secrets 'ADMIN_PASSWORD')"
if ($NoDemo) { exit 0 }

Write-Step '5 of 5: The demo'
Write-Host 'First the good version, which should pass.'
Invoke-Demo 'SUCCESS'
Write-Host ''
Write-Host 'Now a pull request with a bug is opened and merged.'
Publish-DemoBug $demo
# Otherwise a second demo within 24 hours counts as a repeat and stays silent.
docker exec triage-agent rm -rf /home/jenkins/.jenkins-triage
Invoke-Demo 'FAILURE'
Save-ContainerLogs

Write-Host ''
Write-Host 'Done. Look in your channels for the messages.' -ForegroundColor Green

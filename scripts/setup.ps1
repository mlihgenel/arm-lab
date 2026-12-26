# The Windows counterpart of setup.sh: sets up arm-lab in this folder and opens it. Everything goes
# into .venv here, and no other Python environment on the computer changes. Run it with start.cmd:
#
#   .\start.cmd           set up the panel and the simulated arm if they are not there, and open
#   .\start.cmd arms      add LeRobot and PyTorch, for real arms
#   .\start.cmd update    get the newest arm-lab
#   .\start.cmd clean     remove .venv; settings, datasets and models stay
#
# It needs uv (https://docs.astral.sh/uv/) or Python 3.10 to 3.13. Works in Windows PowerShell 5.1.

$Root = Split-Path -Parent $PSScriptRoot
$Venv = Join-Path $Root ".venv"
$Mark = Join-Path $Venv ".arm-lab"
$Python = Join-Path (Join-Path $Venv "Scripts") "python.exe"
$Armlab = Join-Path (Join-Path $Venv "Scripts") "armlab.exe"
$Fits = "import importlib.util, sys; sys.exit(not ((3, 10) <= sys.version_info[:2] <= (3, 13) and sys.maxsize > 2**32 and importlib.util.find_spec('ensurepip')))"

function Stop-Setup([string[]]$Lines) {
    [Console]::Error.WriteLine("`nerror: " + ($Lines -join "`n"))
    exit 1
}

# True when the command ends well. Its output is only wanted when it fails to say why, so: never.
function Test-Command([string]$Name, [string[]]$Words) {
    if (-not (Get-Command $Name -ErrorAction SilentlyContinue)) { return $false }
    & $Name @Words *> $null
    return $LASTEXITCODE -eq 0
}

# Windows does not replace the files of a program that runs, and an agent may be moving an arm.
function Assert-NotRunning {
    if (Test-Command $Armlab @("status")) {
        Stop-Setup "arm-lab is running. Disconnect the arm, run 'armlab stop', and then do this again."
    }
}

# .venv\.arm-lab says what was installed, for which pyproject.toml, and in which folder: the commands
# in .venv name the folder, so they stop working when it is moved.
function Get-Needs { (Get-FileHash (Join-Path $Root "pyproject.toml")).Hash }
function Read-Mark {
    if (Test-Path $Mark) { return @(Get-Content $Mark -Encoding UTF8) + @("", "", "") }
    return @("", "", "")
}
function Write-Mark([string]$Extras, [string]$Built) {
    Set-Content $Mark -Encoding UTF8 -Value @($Extras, $Built, $Root)
}
function Test-Ready {
    $was = Read-Mark
    return ($was[1] -eq (Get-Needs)) -and ($was[2] -eq $Root) -and (Test-Path $Armlab) -and
        (Test-Command $Python @("-c", "pass"))
}

function Install-ArmLab([string]$Extras) {
    if (-not [Environment]::Is64BitOperatingSystem) { Stop-Setup "arm-lab needs a 64-bit Windows." }
    Assert-NotRunning
    $was = Read-Mark
    $uv = Test-Command "uv" @("--version")
    $base = $null
    if (-not $uv) {
        foreach ($try in @("py", "-3.12"), @("py", "-3.13"), @("py", "-3.11"), @("py", "-3.10"), @("python")) {
            $first = @($try | Select-Object -Skip 1)
            if (Test-Command $try[0] ($first + @("-c", $Fits))) { $base = $try; break }
        }
        if (-not $base) {
            Stop-Setup @("arm-lab needs uv or Python 3.10 to 3.13 (64-bit), and neither was found.",
                "Install one of them, open a new terminal, and do this again:",
                "  winget install --id astral-sh.uv        (it also brings Python)",
                "  winget install --id Python.Python.3.12")
        }
    }
    $moved = $was[2] -and ($was[2] -ne $Root)
    if ((-not $moved) -and (Test-Command $Python @("-c", "pass"))) {
        if (-not (Test-Command $Python @("-c", $Fits))) {
            Stop-Setup @("The Python in .venv does not fit arm-lab, which needs 3.10 to 3.13.",
                "Remove it with '.\start.cmd clean', and do this again.")
        }
    } else {
        if ($uv) { & uv venv --clear --quiet --managed-python --python 3.12 $Venv }
        else {
            $first = @($base | Select-Object -Skip 1)
            & $base[0] @first -m venv --clear $Venv
        }
        if ($LASTEXITCODE -ne 0) { Stop-Setup "The environment could not be made." }
    }
    Write-Mark $Extras "unfinished"
    if ($Extras -eq "sim") { Write-Host "Installing the panel and the simulated arm into .venv. This can take a minute or two." }
    else { Write-Host "Installing LeRobot and PyTorch into .venv. This can take some minutes." }
    if ($uv) { & uv pip install --python $Python -e ".[$Extras]" }
    else {
        if (-not (Test-Command $Python @("-m", "pip", "--version"))) { & $Python -m ensurepip | Out-Null }
        & $Python -m pip install -e ".[$Extras]"
    }
    if ($LASTEXITCODE -ne 0) { Stop-Setup "The installation did not finish. Do this again; what was downloaded is kept." }
    if (-not (Test-Command $Armlab @("--version"))) { Stop-Setup "arm-lab was installed but does not start: $Armlab" }
    Write-Mark $Extras (Get-Needs)
}

function Get-Wanted { $was = Read-Mark; if ($was[0]) { $was[0] } else { "sim" } }

$Task = "start"
$Rest = @($args)
if ($Rest.Count -and -not "$($Rest[0])".StartsWith("-")) {
    $Task = $Rest[0]
    $Rest = @($Rest | Select-Object -Skip 1)
}
Set-Location $Root

switch ($Task) {
    "start" {
        if (-not (Test-Ready)) {
            Install-ArmLab (Get-Wanted)
            Write-Host ""
            Write-Host "arm-lab is ready, in .venv of this folder. '.\start.cmd' opens it again. For all other"
            Write-Host "commands, such as 'armlab stop', do this once in every new terminal:"
            Write-Host "  .venv\Scripts\activate"
            Write-Host ""
        }
        & $Armlab open @Rest
        exit $LASTEXITCODE
    }
    "arms" {
        if ((Test-Ready) -and ((Get-Wanted) -eq "lerobot,sim")) { Write-Host "LeRobot and PyTorch are already here." }
        else { Install-ArmLab "lerobot,sim" }
        Write-Host ""
        Write-Host "Plug in the arms, open the panel with '.\start.cmd', and choose 'Set up your arms'."
    }
    "update" {
        if (-not (Test-Path (Join-Path $Root ".git"))) {
            Stop-Setup "This folder did not come from 'git clone', so git cannot update it."
        }
        Assert-NotRunning
        & git -C $Root pull --ff-only
        if ($LASTEXITCODE -ne 0) { Stop-Setup "git could not update this folder and says why above. Nothing was changed." }
        # The pull may have changed this file: go on with the new one.
        & (Join-Path $PSScriptRoot "setup.ps1") refresh
        exit $LASTEXITCODE
    }
    "refresh" {
        if (-not (Test-Path $Venv)) { Write-Host "Now set it up with '.\start.cmd'."; exit 0 }
        if (-not (Test-Ready)) { Install-ArmLab (Get-Wanted) }
        Write-Host "Up to date: $(& $Armlab --version)"
    }
    "clean" {
        Assert-NotRunning
        if (Test-Path $Venv) { Remove-Item -Recurse -Force $Venv -ErrorAction Stop }
        Write-Host "Removed .venv. Your settings are still in %APPDATA%\armlab, your datasets and models in %LOCALAPPDATA%\armlab."
    }
    default {
        Stop-Setup @("Unknown: $Task. There are: .\start.cmd, .\start.cmd arms, .\start.cmd update, .\start.cmd clean")
    }
}
exit 0

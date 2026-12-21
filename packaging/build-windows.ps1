# Native Windows build; run from PowerShell with Python 3.12 installed.
param([string]$Python = "python")
$ErrorActionPreference = "Stop"

function Invoke-Checked {
    param([string]$Executable, [string[]]$Arguments)
    & $Executable @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$Executable failed (exit code $LASTEXITCODE)"
    }
}

$Root = Split-Path -Parent $PSScriptRoot
Push-Location $Root
try {
    Invoke-Checked $Python @("-c", "import sys, struct; assert sys.platform == 'win32' and sys.version_info >= (3, 10) and struct.calcsize('P') == 8, 'Use native 64-bit Windows Python 3.10+'")
    $Build = Join-Path $Root "build\windows"
    $Venv = Join-Path $Build "venv"
    $Dist = Join-Path $Root "dist"
    $Bundle = Join-Path $Dist "WordStudy"
    $Icons = Join-Path $Build "icons"
    $License = Join-Path $Root "LICENSE"
    if (-not (Test-Path -LiteralPath $License -PathType Leaf)) {
        throw "Missing source license: $License"
    }
    New-Item -ItemType Directory -Force -Path $Build, $Dist | Out-Null

    Invoke-Checked $Python @("-m", "venv", $Venv)
    $Py = Join-Path $Venv "Scripts\python.exe"
    Invoke-Checked $Py @("-m", "pip", "install", "--upgrade", "pip")
    Invoke-Checked $Py @("-m", "pip", "install", "--only-binary=wxPython", ".", "pyinstaller>=6,<7", "Pillow>=10")
    Invoke-Checked $Py @("-c", "import wx, wx.stc, wx.html; print('wxPython', wx.version())")
    Invoke-Checked $Py @("packaging/build-icons.py", $Icons)
    Invoke-Checked $Py @("-m", "unittest", "discover", "-s", "tests", "-v")

    # Use the same default entry point as macOS; no MSYS2 or GTK bindings.
    Invoke-Checked $Py @(
        "-m", "PyInstaller", "--noconfirm", "--clean", "--onedir", "--windowed",
        "--name", "WordStudy", "--icon", (Join-Path $Icons "WordStudy.ico"),
        "--paths", $Root, "--hidden-import", "wx.stc", "--hidden-import", "wx.html",
        "--exclude-module", "gi", "--collect-data", "certifi",
        "--copy-metadata", "certifi", "--add-data", "${License}:.",
        "--workpath", (Join-Path $Build "pyinstaller"),
        "--specpath", $Build, "--distpath", $Dist,
        (Join-Path $Root "packaging/windows_entry.py")
    )

    $Exe = Join-Path $Bundle "WordStudy.exe"
    if (-not (Test-Path -LiteralPath $Exe -PathType Leaf)) {
        throw "Missing bundled executable: $Exe"
    }
    # PyInstaller resolves data sources relative to the generated spec file.
    # Confirm the absolute source path resulted in the expected bundled license.
    $BundledLicense = Join-Path $Bundle "_internal\LICENSE"
    if (-not (Test-Path -LiteralPath $BundledLicense -PathType Leaf)) {
        throw "Missing bundled license: $BundledLicense"
    }
    if ((Get-FileHash -LiteralPath $BundledLicense).Hash -ne (Get-FileHash -LiteralPath $License).Hash) {
        throw "Bundled license differs from the source license"
    }
    $Process = Start-Process -FilePath $Exe -ArgumentList "--check-imports" -Wait -PassThru
    if ($Process.ExitCode -ne 0) {
        throw "Frozen import or CA bundle check failed (exit code $($Process.ExitCode))"
    }

    @'
WordStudy - Windows portable build
Launch WordStudy.exe in this folder.
Keep the entire folder together (including _internal).
Your modules, notes and preferences are kept under %LOCALAPPDATA%\WordStudyWX.
This application is unsigned; Windows may display an unknown-publisher warning.
'@ | Set-Content -Encoding UTF8 -LiteralPath (Join-Path $Bundle "README-Windows.txt")

    $Arch = (& $Py -c 'import platform; print(platform.machine().lower())').Trim()
    if ($LASTEXITCODE -ne 0) { throw "Could not determine Python architecture" }
    if ($Arch -eq "amd64") { $Arch = "x64" }
    $Zip = Join-Path $Dist "WordStudy-Windows-$Arch.zip"
    if (Test-Path -LiteralPath $Zip) { Remove-Item -LiteralPath $Zip -Force }
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [System.IO.Compression.ZipFile]::CreateFromDirectory(
        $Bundle, $Zip, [System.IO.Compression.CompressionLevel]::Optimal, $true
    )
    Write-Host "Bundle: $Bundle"
    Write-Host "ZIP: $Zip"
}
finally {
    Pop-Location
}

$ErrorActionPreference = 'Stop'
Push-Location (Split-Path $PSScriptRoot -Parent)
try {
    $python = '.\.venv\Scripts\python.exe'
    $iscc = @("$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe", "C:\Program Files (x86)\Inno Setup 6\ISCC.exe") |
        Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
    if (!$iscc) { throw 'Instale Inno Setup 6' }
    & $python packaging/icon.py
    if ($LASTEXITCODE) { throw 'Erro ao gerar o ícone' }
    $assets = @('--add-data', "$PWD\tm947sd\mobile.html:tm947sd")
    & $python -m PyInstaller --onefile --windowed --noconfirm --name TM947SD --paths . --specpath build --icon "$PWD\build\TM947SD.ico" --add-data "$PWD\build\TM947SD.ico:tm947sd" --version-file "$PWD\packaging\version.txt" --exclude-module PIL @assets packaging/launcher.py
    if ($LASTEXITCODE) { throw 'Falha no PyInstaller' }
    & $iscc /Qp packaging/installer.iss
    if ($LASTEXITCODE) { throw 'Falha ao compilar instalador' }
    Get-FileHash dist/*.exe
} finally {
    Pop-Location
}

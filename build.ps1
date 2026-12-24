# Builds <OutDir>\결과확인도구\결과확인도구.exe. Everything stays inside this folder.
# The automatic check runs the exe in dist, so building there is only for replacing it: build.ps1 -OutDir dist
param([string]$OutDir = 'dist-next')
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$env:PYINSTALLER_CONFIG_DIR = "$PSScriptRoot\.work\pyinstaller"
$env:PATH = "$env:SystemRoot\System32;$env:SystemRoot"  # else DLLs of other programs on this PC get packed too
$exclude = 'socket','_socket','ssl','_ssl','select','_hashlib','asyncio','_asyncio','_overlapped','multiprocessing','_multiprocessing','http','ftplib','smtplib','xmlrpc','urllib.request','PIL','numpy','lxml','pytest','setuptools','pip','tkinter','_tkinter','PySide6.QtNetwork','PySide6.QtQml','PySide6.QtQuick','PySide6.QtOpenGL' |
    ForEach-Object { '--exclude-module', $_ }
& .\.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean --windowed --onedir --name '결과확인도구' `
    --icon "$PSScriptRoot\src\icon.ico" --add-data "$PSScriptRoot\src\icon.ico;." `
    --add-data "$PSScriptRoot\design\fonts\*.ttf;fonts" --add-data "$PSScriptRoot\design\icons\*.svg;icons" --paths src `
    --runtime-hook "$PSScriptRoot\src\check_hook.py" `
    --workpath .work\build --specpath .work --distpath $OutDir @exclude src\main.py
if ($LASTEXITCODE) { exit $LASTEXITCODE }

# What the window does not use: software OpenGL, translations, networking, and plugins other than these.
$app = Join-Path $OutDir '결과확인도구'
$qt = "$app\_internal\PySide6"
$keep = 'qwindows.dll','qico.dll'
Get-ChildItem "$qt\plugins" -Recurse -File | Where-Object { $keep -notcontains $_.Name } | Remove-Item
Get-ChildItem "$qt\*" -Include 'opengl32sw.dll','d3dcompiler_*.dll','Qt6Network.dll','Qt6Qml*.dll','Qt6Quick*.dll','Qt6OpenGL.dll','Qt6Pdf.dll','Qt6VirtualKeyboard.dll' | Remove-Item
if (Test-Path "$qt\translations") { Remove-Item "$qt\translations" -Recurse }
# LGPL: the license texts and where to get the sources go with the program.
Copy-Item "$PSScriptRoot\licenses" $app -Recurse

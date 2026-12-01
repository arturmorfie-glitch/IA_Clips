$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$pythonw = Join-Path $root "venv\Scripts\pythonw.exe"
$launcher = Join-Path $root "launch_ui.py"

if (-not (Test-Path -LiteralPath $pythonw -PathType Leaf)) {
    throw "No se encontró el Python sin consola del entorno virtual: $pythonw"
}
if (-not (Test-Path -LiteralPath $launcher -PathType Leaf)) {
    throw "No se encontró el lanzador de ViralClip: $launcher"
}

$desktop = [Environment]::GetFolderPath("Desktop")
$shortcutPath = Join-Path $desktop "ViralClip Studio.lnk"
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($shortcutPath)
$shortcut.TargetPath = $pythonw
$shortcut.Arguments = '"' + $launcher + '"'
$shortcut.WorkingDirectory = $root
$shortcut.Description = "Inicia ViralClip Studio sin abrir una terminal"
$shortcut.IconLocation = "$pythonw,0"
$shortcut.Save()

Write-Output "Acceso directo creado: $shortcutPath"

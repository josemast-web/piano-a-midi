# Makes .mid and .midi files open in "Reproductor MIDI" for the current user.
# Run it again if this folder is moved.
$ErrorActionPreference = 'Stop'
$python = Join-Path $PSScriptRoot '.venv\Scripts\pythonw.exe'
$player = Join-Path $PSScriptRoot 'Reproductor MIDI.pyw'
$icon = Join-Path $PSScriptRoot 'piano.ico'
foreach ($file in $python, $player, $icon) {
    if (-not (Test-Path -LiteralPath $file)) { throw "Missing: $file" }
}

# Windows already has .mid assigned to the type "MIDI File"; this defines what that type opens.
$type = 'HKCU:\Software\Classes\MIDI File'
$old = Get-ItemProperty -LiteralPath "$type\shell\open\command" -ErrorAction SilentlyContinue
if ($old) { "Previous command: $($old.'(default)')" }
New-Item -Path "$type\DefaultIcon" -Force | Out-Null
New-Item -Path "$type\shell\open\command" -Force | Out-Null
Set-Item -LiteralPath $type -Value 'Archivo MIDI'
Set-ItemProperty -LiteralPath $type -Name FriendlyTypeName -Value 'Archivo MIDI'
Set-Item -LiteralPath "$type\DefaultIcon" -Value "`"$icon`",0"
Set-Item -LiteralPath "$type\shell\open" -Value 'Abrir con Reproductor MIDI'
Set-Item -LiteralPath "$type\shell\open\command" -Value "`"$python`" -B `"$player`" `"%1`""

foreach ($extension in '.mid', '.midi') {
    $key = "HKCU:\Software\Classes\$extension"
    if (-not (Test-Path -LiteralPath $key)) { New-Item -Path $key | Out-Null }
    Set-Item -LiteralPath $key -Value 'MIDI File'
}

# Tell Explorer to refresh its associations.
Add-Type -Namespace Win32 -Name Shell -MemberDefinition '[System.Runtime.InteropServices.DllImport("shell32.dll")] public static extern void SHChangeNotify(int e, uint f, System.IntPtr a, System.IntPtr b);'
[Win32.Shell]::SHChangeNotify(0x08000000, 0, [IntPtr]::Zero, [IntPtr]::Zero)
"OK: $((Get-Item -LiteralPath "$type\shell\open\command").GetValue(''))"

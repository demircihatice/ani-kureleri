[CmdletBinding(DefaultParameterSetName = 'Photo')]
param(
    [Parameter(ParameterSetName = 'Photo', Position = 0)]
    [string] $Photo = (Join-Path ([Environment]::GetFolderPath('Desktop')) 'test.jpg'),

    [Parameter(ParameterSetName = 'Folder', Mandatory)]
    [string] $Folder,

    [string] $ExpectedLabels,
    [switch] $Json
)

$ErrorActionPreference = 'Stop'
$artifacts = Join-Path $PSScriptRoot 'artifacts'
$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
$runtime = Join-Path $artifacts 'A30\runtime'
$opencv = Join-Path $artifacts 'A30\detector\runtime'
$permission = Join-Path $artifacts 'A30.4\permission_record.txt'
$format = if ($Json) { 'json' } else { 'text' }
$arguments = @('-m', 'ani_kureleri_ml.compare_transfer_photos', '--artifacts', $artifacts,
    '--permission', $permission, '--format', $format)
if ($PSCmdlet.ParameterSetName -eq 'Folder') {
    if (-not (Test-Path -LiteralPath $Folder -PathType Container)) { throw "Klasor bulunamadi: $Folder" }
    $arguments += @('--folder', (Resolve-Path -LiteralPath $Folder).Path)
} else {
    if (-not (Test-Path -LiteralPath $Photo -PathType Leaf)) { throw "Fotograf bulunamadi: $Photo" }
    $arguments += (Resolve-Path -LiteralPath $Photo).Path
}
if ($ExpectedLabels) {
    $arguments += @('--expected-labels', (Resolve-Path -LiteralPath $ExpectedLabels).Path)
}

$previousPath = $env:PYTHONPATH
try {
    $env:PYTHONPATH = (@($runtime, $opencv, $previousPath) | Where-Object { $_ }) -join [IO.Path]::PathSeparator
    & $python @arguments
    if ($LASTEXITCODE -ne 0) { throw "Fotoğraf analizi hata koduyla durdu: $LASTEXITCODE" }
} finally {
    $env:PYTHONPATH = $previousPath
}

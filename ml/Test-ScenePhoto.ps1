[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [string] $Photo = (Join-Path ([Environment]::GetFolderPath('Desktop')) 'test.jpg'),
    [switch] $Json
)

$ErrorActionPreference = 'Stop'
$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
$checkpoint = Join-Path $PSScriptRoot 'artifacts\A31.3\best_head.pt'
$weights = Join-Path $PSScriptRoot 'artifacts\pretrained\checkpoints\resnet18-f37072fd.pth'
if (-not (Test-Path -LiteralPath $Photo -PathType Leaf)) { throw "Fotograf bulunamadi: $Photo" }
$arguments = @('-m', 'ani_kureleri_ml.scene_photo', (Resolve-Path -LiteralPath $Photo).Path,
    '--checkpoint', $checkpoint, '--weights', $weights)
if ($Json) { $arguments += '--json' }
& $python @arguments
if ($LASTEXITCODE -ne 0) { throw "Sahne analizi hata koduyla durdu: $LASTEXITCODE" }

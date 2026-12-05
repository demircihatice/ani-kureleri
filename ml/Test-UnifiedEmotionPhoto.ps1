[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [string] $Photo = (Join-Path ([Environment]::GetFolderPath('Desktop')) 'test.jpg'),
    [string] $DecisionConfig,
    [string] $Target,
    [ValidateSet('anger', 'shame', 'joy', 'disgust', 'sadness', 'surprise', 'fear', 'alexithymia')]
    [string] $Emotion,
    [string] $FeedbackFile,
    [switch] $Json
)

$ErrorActionPreference = 'Stop'
$artifacts = Join-Path $PSScriptRoot 'artifacts'
$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $Photo -PathType Leaf)) { throw "Fotograf bulunamadi: $Photo" }
$arguments = @('-m', 'ani_kureleri_ml.unified_photo', (Resolve-Path -LiteralPath $Photo).Path,
    '--artifacts', $artifacts, '--permission', (Join-Path $artifacts 'A30.4\permission_record.txt'))
if ($DecisionConfig) { $arguments += @('--decision-config', (Resolve-Path -LiteralPath $DecisionConfig).Path) }
if ($Target) { $arguments += @('--target', $Target) }
if ($Emotion) { $arguments += @('--emotion', $Emotion) }
if ($FeedbackFile) { $arguments += @('--feedback-file', $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($FeedbackFile)) }
if ($Json) { $arguments += '--json' }

$previousPath = $env:PYTHONPATH
$previousEncoding = $env:PYTHONIOENCODING
try {
    $env:PYTHONPATH = (@((Join-Path $artifacts 'A30\runtime'), (Join-Path $artifacts 'A30\detector\runtime'),
        $previousPath) | Where-Object { $_ }) -join [IO.Path]::PathSeparator
    $env:PYTHONIOENCODING = 'utf-8'
    & $python @arguments
    if ($LASTEXITCODE -ne 0) { throw "Birlesik analiz hata koduyla durdu: $LASTEXITCODE" }
} finally {
    $env:PYTHONPATH = $previousPath
    $env:PYTHONIOENCODING = $previousEncoding
}

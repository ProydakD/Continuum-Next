param(
  [Parameter(Mandatory=$true)][string]$Python,
  [Parameter(Mandatory=$true)][string]$Work,
  [string]$Shell = 'sh',
  [switch]$FullSuite,
  [switch]$P3
)
$ErrorActionPreference = 'Stop'
$Root = (Resolve-Path "$PSScriptRoot/../../..").Path
$Kit = (Resolve-Path "$Root/.work/CN271-T4").Path
$Python = (Resolve-Path -LiteralPath $Python).Path
$Work = [IO.Path]::GetFullPath($Work)
if (Test-Path -LiteralPath $Work) { throw 'New workspace required' }
$null = New-Item -ItemType Directory -Path "$Work/src"
$Base = '7940fff141ddd054cd996d32508b098edc7d7456'
$Patch = Join-Path $PSScriptRoot 'DIFF_FILE.patch'
$Wheel = Join-Path $PSScriptRoot 'wheel/continuum_next-2.7.1-py3-none-any.whl'
$Manifest = Get-Content "$PSScriptRoot/files.json" -Raw -Encoding UTF8 | ConvertFrom-Json
function Check-Exit([int]$Expected=0) {
  if ($LASTEXITCODE -ne $Expected) { throw "exit $LASTEXITCODE, expected $Expected" }
}
function Check-Tree([string]$State) {
  foreach ($Pair in $Manifest.files.PSObject.Properties) {
    $Path = Join-Path "$Work/src" $Pair.Name
    $Want = $Pair.Value.$State
    if ($null -eq $Want) {
      if (Test-Path -LiteralPath $Path) { throw "Unexpected $Path" }
    } elseif ((Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash -ne $Want) {
      throw "Changed $Path"
    }
  }
}
function Check-Stage([string]$Stage) {
  & $Python -I -B -X utf8 "$Kit/check_271.py" --repo . --stage $Stage
  Check-Exit
}
function Apply-Product {
  git -c core.autocrlf=false apply --whitespace=error-all $Patch
  Check-Exit
  Check-Tree new
}
if ((Get-FileHash $Patch).Hash -ne '0072a7cb704144cc5e208e89243e88a76899541369afbcce71d79d4f3c98b5bd') { throw 'Patch digest' }
if ((Get-FileHash $Wheel).Hash -ne 'b02116bd003b87ae827ecd5eef245e7fdbc6b0057bd49fd7328a9d66416aa136') { throw 'Wheel digest' }
git -C $Root archive --format=tar -o "$Work/base.tar" $Base
Check-Exit
tar -xf "$Work/base.tar" -C "$Work/src"
Check-Exit
Push-Location "$Work/src"
try {
  Check-Tree old
  Check-Stage before
  Apply-Product
  Check-Stage after
  & $Python -I -B -X utf8 "$Kit/check_compat.py" --repo . --expect 2.7.1 --wheel $Wheel
  Check-Exit
  & $Python -I -B -X utf8 "$Kit/reviews/270/verify.py" --stage after --repo . --out "$Work/old.json"
  Check-Exit
  & $Python -B -X utf8 -m examples.planning_session demo
  Check-Exit
  if ($FullSuite) {
    & $Python -B -X utf8 -m unittest discover -s tests -v
  } else {
    & $Python -B -X utf8 -m unittest discover -s tests -p 'test_271*.py' -v
  }
  Check-Exit
  if ($P3) {
    & $Python -B -X utf8 "$PSScriptRoot/replay.py" --repo "$Work/src" --kit $Kit --work "$Work/p3"
    Check-Exit
  }
  & $Shell "$PSScriptRoot/ROLLBACK.sh" "$Work/src"
  Check-Exit
  Check-Tree old
  Check-Stage before
  Apply-Product
  Check-Stage after
  Write-Output 'PASS standalone product, rollback and re-apply'
} finally { Pop-Location }

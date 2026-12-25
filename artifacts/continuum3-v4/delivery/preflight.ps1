param(
  [Parameter(Mandatory=$true)][string]$Python,
  [Parameter(Mandatory=$true)][string]$Source,
  [Parameter(Mandatory=$true)][string]$Run,
  [Parameter(Mandatory=$true)][string]$Vault,
  [Parameter(Mandatory=$true)][ValidateSet("open","check")][string]$Phase,
  [Parameter(Mandatory=$true)][string]$Tokenizer,
  [int]$Jobs=4
)
$ErrorActionPreference = 'Stop'
$Python=(Resolve-Path -LiteralPath $Python).Path
$Run=[IO.Path]::GetFullPath($Run)
$Vault=[IO.Path]::GetFullPath($Vault)
$Cache = $env:TIKTOKEN_CACHE_DIR
$env:TIKTOKEN_CACHE_DIR=(Resolve-Path -LiteralPath $Tokenizer).Path
$Audit=$Run+'-audit'
$Tables=$Run+'-tables'
function Trial {
  Write-Output ("command: " + ($args -join ' '))
  & $Python -B -X utf8 -m experiments.continuum3_v4 @args --root $Run --vault $Vault --jobs $Jobs
  if ($LASTEXITCODE -ne 0) { throw "exit $LASTEXITCODE" }
  Write-Output 'exit: 0'
}
Push-Location -LiteralPath $Source
try {
  Trial prepare --phase $Phase
  Trial verify
  Trial dry-run
  Trial budget
  Trial run --take 2
  Trial status
  Trial resume
  if ($Phase -eq "open") {
    foreach ($Verb in "sync","resume") {
      & $Python -B -X utf8 -m experiments.continuum3_v4.trajectory_open $Verb "$Run/trials/III"
      if ($LASTEXITCODE -ne 0) { throw "III $Verb exit $LASTEXITCODE" }
    }
  }
  Trial recount --out $Audit
  Trial report --audit $Audit --out $Tables
} finally {
  Pop-Location
  $env:TIKTOKEN_CACHE_DIR=$Cache
}

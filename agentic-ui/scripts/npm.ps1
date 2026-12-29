param([Parameter(ValueFromRemainingArguments = $true)][string[]]$NpmArguments)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path $PSScriptRoot -Parent
$nodePathFile = Join-Path $projectRoot '.tools/node-path.txt'
if (Test-Path -LiteralPath $nodePathFile) {
    $agenticNode = (Get-Content -LiteralPath $nodePathFile -Raw).Trim()
    $env:Path = "$agenticNode;$env:Path"
    & (Join-Path $agenticNode 'node.exe') (Join-Path $agenticNode 'node_modules/npm/bin/npm-cli.js') @NpmArguments
} else {
    & npm.cmd @NpmArguments
}
exit $LASTEXITCODE

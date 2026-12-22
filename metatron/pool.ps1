$ErrorActionPreference = 'Stop'
$env:PATH = "C:\Program Files\Docker\Docker\resources\bin;C:\Program Files\GitHub CLI;C:\Python315;" + $env:PATH
$poolDirectory = $PSScriptRoot
$python = 'C:\Python315\python.exe'
$logPath = Join-Path $poolDirectory 'pool.log'
& $python -B -u (Join-Path $poolDirectory 'pool.py') *>> $logPath
exit $LASTEXITCODE

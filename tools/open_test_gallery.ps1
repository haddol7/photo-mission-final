param([switch]$NoBrowser)
$ErrorActionPreference = 'Stop'
$root = (Get-Item -LiteralPath "$PSScriptRoot/../..").FullName
$url = 'http://127.0.0.1:8567/'
function Test-Gallery {
    try {
        $reply = Invoke-WebRequest -UseBasicParsing -Method Head -Uri $url -TimeoutSec 2
        return ($reply.Headers['X-Photo-Mission-Gallery'] -eq '1')
    } catch {
        return $false
    }
}
if (-not (Test-Gallery)) {
    $worker = Start-Process wsl.exe -WindowStyle Hidden -PassThru -ArgumentList @(
        '-d', 'Ubuntu', '--cd', ('"' + $root + '"'), '--',
        '/home/daeha/.venvs/final_project/bin/python', 'final_project/tools/serve_test_gallery.py'
    )
    for ($attempt = 0; $attempt -lt 30; $attempt++) {
        Start-Sleep -Milliseconds 400
        if (Test-Gallery) { break }
        if ($worker.HasExited) { break }
    }
    if (-not (Test-Gallery)) { throw "Could not reach the gallery at $url" }
}
if (-not $NoBrowser) { Start-Process $url }
Write-Output $url

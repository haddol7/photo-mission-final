param([switch]$NoBrowser)
$ErrorActionPreference = 'Stop'
$root = (Get-Item -LiteralPath "$PSScriptRoot/../..").FullName
$port = 8567
$url = "http://127.0.0.1:$port/"
function Test-Gallery {
    try {
        $reply = Invoke-WebRequest -UseBasicParsing -Method Head -Uri $url -TimeoutSec 2
        return ($reply.Headers['X-Photo-Mission-Gallery'] -eq '1')
    } catch {
        return $false
    }
}
if (-not (Test-Gallery)) {
    # Windows can reserve the default port for virtual networking. Only in that
    # case use a second loopback port. No system reservations need to change.
    $reserved = netsh.exe interface ipv4 show excludedportrange protocol=tcp | Where-Object {
        $_ -match '^\s*(\d+)\s+(\d+)\s*\*?\s*$' -and [int]$Matches[1] -le $port -and [int]$Matches[2] -ge $port
    }
    if ($reserved) {
        $port = 18567
        $url = "http://127.0.0.1:$port/"
    }
}
if (-not (Test-Gallery)) {
    $worker = Start-Process wsl.exe -WindowStyle Hidden -PassThru -ArgumentList @(
        '-d', 'Ubuntu', '--cd', ('"' + $root + '"'), '--',
        '/home/daeha/.venvs/final_project/bin/python', 'final_project/tools/serve_test_gallery.py', '--port', $port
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

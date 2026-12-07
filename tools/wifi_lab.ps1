param(
    [ValidateSet('Start', 'Stop', 'Status')][string]$Action = 'Start',
    [string]$LanIp
)
$ErrorActionPreference = 'Stop'
$projectDir = (Get-Item -LiteralPath "$PSScriptRoot/..").FullName
$frontend = Join-Path $PSScriptRoot 'device_lab/wifi_https.cjs'
$stateDir = Join-Path $env:LOCALAPPDATA 'PhotoMission/wifi-lab'
$recordPath = Join-Path $stateDir 'frontend.json'
$outLog = Join-Path $stateDir 'frontend.log'
$errLog = Join-Path $stateDir 'frontend-error.log'
$httpsPort = 18443
$bootstrapPort = 8081

function Get-LanAddress {
    $addresses = @(foreach ($nic in Get-NetIPConfiguration) {
        if (!$nic.IPv4DefaultGateway -or $nic.NetProfile.NetworkCategory -ne 'Private') { continue }
        foreach ($addr in $nic.IPv4Address.IPAddress) {
            if ($addr -match '^(10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)') { $addr }
        }
    })
    if ($LanIp -and $addresses -contains $LanIp) { return $LanIp }
    if (!$LanIp -and $addresses.Count -eq 1) { return $addresses[0] }
    throw "Select a connected private LAN using -LanIp. Available: $($addresses -join ', ')"
}

function Invoke-Lab([string]$operation, [string]$address) {
    $userHome = (& wsl.exe -d Ubuntu -- printenv HOME | Out-String).Trim()
    if ($LASTEXITCODE -ne 0 -or !$userHome.StartsWith('/')) { throw 'WSL Ubuntu is unavailable.' }
    & wsl.exe -d Ubuntu --cd $projectDir --exec "$userHome/.venvs/final_project/bin/python" tools/device_lab_wsl.py $operation all --wifi-ip $address --https-port $httpsPort
    if ($LASTEXITCODE -ne 0) { throw "WSL Wi-Fi lab operation failed: $operation" }
}

function Read-Frontend {
    if (!(Test-Path -LiteralPath $recordPath)) { return }
    Get-Content -Raw -LiteralPath $recordPath | ConvertFrom-Json
}

function Get-OwnedProcess($saved) {
    if (!$saved) { return }
    $worker = Get-Process -Id ([int]$saved.pid) -ErrorAction SilentlyContinue
    if ($worker -and $worker.ProcessName -eq 'node' -and [string]$worker.StartTime.ToUniversalTime().Ticks -eq $saved.ticks) {
        return $worker
    }
}

function Show-Connection([string]$address) {
    Write-Output "iPhone certificate: http://${address}:${bootstrapPort}/mission-ca.cer"
    Write-Output "iPhone Safari: https://${address}:${httpsPort}/"
    if (Test-Path -LiteralPath $outLog) {
        Get-Content -Encoding UTF8 -LiteralPath $outLog | Select-String -Pattern 'SHA-?256' | ForEach-Object { $_.Line }
    }
}

function Test-PublicCertificate([string]$address) {
    $client = New-Object System.Net.WebClient
    try {
        $client.Proxy = $null
        $bytes = $client.DownloadData("http://${address}:${bootstrapPort}/mission-ca.cer")
        $cert = [System.Security.Cryptography.X509Certificates.X509Certificate2]::new($bytes)
        return $cert.Subject -like '*Photo Mission*'
    } catch { return $false }
    finally { $client.Dispose() }
}

$gate = [System.Threading.Mutex]::new($false, 'Local\PhotoMissionWiFiLabControl')
try {
    try { $acquired = $gate.WaitOne(0) } catch [System.Threading.AbandonedMutexException] { $acquired = $true }
    if (!$acquired) { throw 'Another Wi-Fi lab operation is in progress.' }
    $saved = Read-Frontend
    $running = Get-OwnedProcess $saved
    if ($Action -eq 'Stop') {
        if ($running) { $running.Kill(); $running.WaitForExit() }
        # Wi-Fi units are isolated from the USB and cloud workers; allow offline stop.
        $oldAddress = if ($saved) { $saved.address } else { '192.168.0.1' }
        Invoke-Lab stop $oldAddress
        if ($saved) { Remove-Item -LiteralPath $recordPath }
        Write-Output 'Wi-Fi lab stopped. Local accounts and captures are saved.'
    } elseif ($Action -eq 'Status') {
        if ($running) { Show-Connection $saved.address; Invoke-Lab status $saved.address }
        else { Write-Output 'Windows Wi-Fi frontend is stopped.' }
    } else {
        $address = Get-LanAddress
        if ($running -and $saved.address -ne $address) {
            throw 'LAN address changed. Stop the previous Wi-Fi lab and start it again.'
        }
        Invoke-Lab start $address
        if (!$running) {
            try {
                $node = (Get-Command node.exe).Source
                $null = New-Item -ItemType Directory -Force -Path $stateDir
                $worker = Start-Process $node -ArgumentList @(('"' + $frontend + '"'), '--ip', $address) -WindowStyle Hidden -PassThru -RedirectStandardOutput $outLog -RedirectStandardError $errLog
                for ($i = 0; $i -lt 60; $i++) {
                    if ($worker.HasExited) { throw ((Get-Content -Raw -LiteralPath $errLog) + ' HTTPS frontend exited.') }
                    if (Test-PublicCertificate $address) { break }
                    Start-Sleep -Milliseconds 250
                }
                if ($worker.HasExited -or !(Test-PublicCertificate $address)) { throw 'Wi-Fi frontend failed to start.' }
                @{ pid = $worker.Id; ticks = [string]$worker.StartTime.ToUniversalTime().Ticks; address = $address } |
                    ConvertTo-Json | Set-Content -Encoding ASCII -LiteralPath $recordPath
            } catch {
                if ($worker -and !$worker.HasExited) { $worker.Kill() }
                Invoke-Lab stop $address
                throw
            }
        } elseif (!(Test-PublicCertificate $address)) {
            throw 'The Wi-Fi frontend is unreachable. Stop the lab and start it again.'
        }
        Show-Connection $address
    }
} finally {
    if ($acquired) { $gate.ReleaseMutex() }
    $gate.Dispose()
}

# Start a fresh simulator + database pair; preserve previous project volumes.
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
function Assert-Docker([string]$step) {
    if ($LASTEXITCODE -ne 0) { throw "Docker failed: $step" }
}
docker info --format '{{.ServerVersion}}'
Assert-Docker 'engine check'
$running = @(docker ps --filter 'label=com.docker.compose.project' --format '{{.Labels}}' | ForEach-Object {
    if ($_ -match '(?:^|,)com\.docker\.compose\.project=([^,]+)') {
        $Matches[1]
    }
})
Assert-Docker 'list running projects'
$old = @($running | Where-Object { $_ -eq 'smart-campus-demo' -or $_ -match '^smart-campus-demo-[0-9a-f]{12}$' } | Sort-Object -Unique)
foreach ($name in $old) {
    docker compose -p $name stop
    Assert-Docker "stop $name"
}
$project = 'smart-campus-demo-' + [guid]::NewGuid().ToString('N').Substring(0,12)
$env:COMPOSE_PROJECT_NAME = $project
docker compose up -d --build
Assert-Docker 'start fresh demo'
$grading = Get-Content grading.json -Raw | ConvertFrom-Json
$base = "http://localhost:$($grading.api_port)/api/v1"
$password = if ($env:VIEWER_PW) { $env:VIEWER_PW } else { $grading.accounts.viewer.password }
$body = @{username=$grading.accounts.viewer.username; password=$password} | ConvertTo-Json -Compress
$deadline = (Get-Date).AddSeconds(120)
$headers = $null
$ready = $false
while ((Get-Date) -lt $deadline) {
    try {
        if (-not $headers) {
            $login = Invoke-RestMethod -Uri "$base/auth/login" -Method Post -ContentType 'application/json' -Body $body -TimeoutSec 5
            $headers = @{Authorization="Bearer $($login.access_token)"}
        }
        $raw = docker compose exec -T sim simctl list --json 2>$null
        if ($LASTEXITCODE -ne 0) { throw 'Simulator not ready' }
        $expected = @((($raw -join "`n") | ConvertFrom-Json) | ForEach-Object { $_ })
$actual = @((Invoke-RestMethod -Uri "$base/devices" -Headers $headers -TimeoutSec 5) | ForEach-Object { $_ })
        $missing = @($expected | Where-Object { $id = $_.device_id; -not ($actual | Where-Object { $_.device_id -eq $id -and $_.status -eq 'online' -and ($_.type -eq 'door' -or $null -ne $_.last_seen) }) })
        Write-Host "Ready: $($expected.Count - $missing.Count)/$($expected.Count)"
        if ($expected.Count -gt 0 -and $missing.Count -eq 0) { $ready = $true; break }
    } catch { $headers = $null }
    Start-Sleep -Seconds 3
}
Write-Host "Compose project: $project"
Write-Host "Dashboard: http://localhost:$($grading.api_port)"
if (-not $ready) { throw 'Readiness timed out. Check docker compose ps and docker compose logs. No data was deleted.' }
Write-Host 'Demo ready. Previous database volumes are preserved.'

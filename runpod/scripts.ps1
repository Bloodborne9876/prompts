if (-not $env:RUNPOD_API_KEY) { $env:RUNPOD_API_KEY = [Environment]::GetEnvironmentVariable("RUNPOD_API_KEY", "User") }
if (-not $env:RUNPOD_API_KEY) { throw "RUNPOD_API_KEY が未設定です" }
$ErrorActionPreference = "Stop"
$h = @{ Authorization = "Bearer $env:RUNPOD_API_KEY" }
$base = "https://api.runpod.ai/v2/7spcs7nztb345r"
$body = @{ input = @{ messages = @(@{ role = "user"; content = "Reply with exactly one word: hello" }) } } | ConvertTo-Json -Depth 5
$job = Invoke-RestMethod -Method Post -Uri "$base/run" -Headers $h -ContentType "application/json" -Body $body
do { Start-Sleep 5; $s = Invoke-RestMethod -Uri "$base/status/$($job.id)" -Headers $h; $s.status } while ($s.status -in "IN_QUEUE","IN_PROGRESS")
$s | ConvertTo-Json -Depth 10
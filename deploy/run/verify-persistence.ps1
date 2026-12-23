param(
    [switch]$KeepLogs
)

# 删除全部容器（不删数据卷）后重新 start，比较文档数/向量数/会话数。
$ErrorActionPreference = "Continue"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$RetrievalEnv = Join-Path $Root "deploy\env\retrieval.env"

function Get-RetrievalToken {
    $line = Get-Content $RetrievalEnv -Encoding UTF8 | Where-Object { $_ -match '^RETRIEVAL_SERVICE_TOKEN=' } | Select-Object -First 1
    if (-not $line) { throw "retrieval.env 缺少 RETRIEVAL_SERVICE_TOKEN" }
    return ($line -replace '^RETRIEVAL_SERVICE_TOKEN=', '').Trim()
}

function Get-SqlCount {
    param([string]$Sql)
    $out = & docker exec rag-mysql mysql -N -B -uroot -prootpass rag -e $Sql 2>$null
    if ($LASTEXITCODE -ne 0 -or -not $out) { throw "查询失败：$Sql" }
    return ([string]($out | Select-Object -Last 1)).Trim()
}

function Get-Counts {
    $docs = Get-SqlCount "SELECT COUNT(*) FROM documents WHERE deleted_at IS NULL;"
    $sessions = Get-SqlCount "SELECT COUNT(*) FROM sessions WHERE deleted_at IS NULL;"
    $headers = @{ "X-Retrieval-Token" = (Get-RetrievalToken) }
    $stats = Invoke-RestMethod -Uri "http://localhost:8100/stats" -Headers $headers -TimeoutSec 10
    return [ordered]@{
        documents = [int]$docs
        sessions  = [int]$sessions
        vectors   = [int]$stats.vectors
    }
}

Write-Host "[1/3] 记录删除容器前的计数"
$before = Get-Counts

Write-Host "[2/3] 删除 8 个容器（保留数据卷）并重新 start"
foreach ($name in @("rag-frontend", "rag-backend", "rag-retrieval", "rag-ldap", "rag-chroma", "rag-minio", "rag-redis", "rag-mysql")) {
    & docker rm -f $name *> $null
}
& (Join-Path $PSScriptRoot "start.ps1") -SkipBuild

Write-Host "[3/3] 比较计数"
$after = Get-Counts
$ok = ($before.documents -eq $after.documents) -and ($before.sessions -eq $after.sessions) -and ($before.vectors -eq $after.vectors)
Write-Host ("{0,-12} {1,8} {2,8}" -f "指标", "删除前", "重建后")
foreach ($key in @("documents", "sessions", "vectors")) {
    Write-Host ("{0,-12} {1,8} {2,8}" -f $key, $before[$key], $after[$key])
}
if ($ok) {
    Write-Host "[PASS] 容器重建后文档数 / 会话数 / 向量数保持不变"
}
else {
    Write-Host "[FAIL] 计数发生变化"
    exit 1
}

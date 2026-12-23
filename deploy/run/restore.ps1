param(
    [string]$Date = ""
)

# 从 backup/<日期>/ 恢复 MySQL / Chroma / MinIO / uploads。
$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$BackupRoot = Join-Path $Root "backup"
if (-not $Date) {
    $latest = Get-ChildItem $BackupRoot -Directory -ErrorAction SilentlyContinue | Sort-Object Name -Descending | Select-Object -First 1
    if (-not $latest) { throw "backup 目录为空，无法恢复" }
    $Date = $latest.Name
}
$Src = Join-Path $BackupRoot $Date
if (-not (Test-Path $Src)) { throw "备份目录不存在：$Src" }
$SrcPosix = $Src -replace "\\", "/"

foreach ($item in @("mysql.sql", "chroma.tgz", "uploads.tgz")) {
    if (-not (Test-Path (Join-Path $Src $item))) { throw "备份缺少 $item" }
}
if (-not (Test-Path (Join-Path $Src "minio-uploads"))) { throw "备份缺少 minio-uploads/" }
if (-not (Test-Path (Join-Path $Src "minio-exports"))) { throw "备份缺少 minio-exports/" }

function Ensure-DataContainers {
    foreach ($name in @("rag-mysql", "rag-minio", "rag-chroma")) {
        $running = & docker ps --filter "name=^/${name}$" --format "{{.Names}}" 2>$null
        if (-not $running) {
            Write-Host "[restore] 数据容器未运行，先启动全栈"
            & (Join-Path $PSScriptRoot "start.ps1") -SkipBuild
            return
        }
    }
}
Ensure-DataContainers

Write-Host "[1/4] 恢复 MySQL"
$cmd = 'docker exec -i rag-mysql mysql -uroot -prootpass < "' + (Join-Path $Src "mysql.sql") + '"'
cmd.exe /c $cmd
if ($LASTEXITCODE -ne 0) { throw "MySQL 恢复失败" }

Write-Host "[2/4] 恢复 Chroma 卷"
& docker stop rag-chroma *> $null
& docker run --rm --user 0 --entrypoint sh `
    -v "rag-chroma-data:/data" -v "${SrcPosix}:/backup" `
    chromadb/chroma:1.5.9 `
    -c "rm -rf /data/* /data/.[!.]* 2>/dev/null || true; tar xzf /backup/chroma.tgz -C /data"
if ($LASTEXITCODE -ne 0) { throw "Chroma 恢复失败" }
& docker start rag-chroma *> $null
$deadline = (Get-Date).AddSeconds(120)
while ((Get-Date) -lt $deadline) {
    try {
        $resp = Invoke-WebRequest -Uri "http://localhost:18010/api/v2/heartbeat" -UseBasicParsing -TimeoutSec 4 -ErrorAction Stop
        if ($resp.StatusCode -eq 200) { break }
    }
    catch { }
    Start-Sleep -Seconds 2
}
if ((Get-Date) -ge $deadline) { throw "Chroma 恢复后未就绪" }

Write-Host "[3/4] 恢复 MinIO 数据（uploads + exports）"
& docker stop rag-minio *> $null
& docker run --rm --user 0 --entrypoint sh `
    -v "rag-minio-data:/data" -v "${SrcPosix}:/backup" `
    bitnamilegacy/minio:latest `
    -c "rm -rf /data/* && mkdir -p /data/rag-uploads /data/rag-exports && cp -a /backup/minio-uploads/. /data/rag-uploads/ && cp -a /backup/minio-exports/. /data/rag-exports/"
if ($LASTEXITCODE -ne 0) { throw "MinIO 恢复失败" }
& docker start rag-minio *> $null
$deadline = (Get-Date).AddSeconds(120)
while ((Get-Date) -lt $deadline) {
    try {
        $resp = Invoke-WebRequest -Uri "http://localhost:9100/minio/health/live" -UseBasicParsing -TimeoutSec 4 -ErrorAction Stop
        if ($resp.StatusCode -eq 200) { break }
    }
    catch { }
    Start-Sleep -Seconds 2
}
if ((Get-Date) -ge $deadline) { throw "MinIO 恢复后未就绪" }

Write-Host "[4/4] 恢复 uploads"
& tar -xzf (Join-Path $Src "uploads.tgz") -C $Root
if ($LASTEXITCODE -ne 0) { throw "uploads 恢复失败" }

# 重启后端和检索服务，确保连接池/缓存重新建立。
foreach ($name in @("rag-backend", "rag-retrieval")) {
    $running = & docker ps --filter "name=^/${name}$" --format "{{.Names}}" 2>$null
    if ($running) { & docker restart $name *> $null }
}
Start-Sleep -Seconds 3
Write-Host "[ok] 已从 backup/$Date 恢复；请执行 deploy/run/status.ps1 确认服务"

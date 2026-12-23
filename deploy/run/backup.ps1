param(
    [string]$Date = (Get-Date -Format "yyyy-MM-dd")
)

# 备份 MySQL / Chroma / MinIO / uploads 到 backup/<日期>/。
$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$RootPosix = $Root -replace "\\", "/"
$Dest = Join-Path $Root "backup\$Date"
$DestPosix = $Dest -replace "\\", "/"

foreach ($name in @("rag-mysql", "rag-minio", "rag-chroma")) {
    $running = & docker ps --filter "name=^/${name}$" --format "{{.Names}}" 2>$null
    if (-not $running) { throw "容器未运行：$name（请先执行 deploy/run/start.ps1）" }
}

if (Test-Path $Dest) { Remove-Item $Dest -Recurse -Force }
New-Item -ItemType Directory -Force -Path $Dest | Out-Null

Write-Host "[1/4] mysqldump -> mysql.sql"
$sqlFile = Join-Path $Dest "mysql.sql"
$cmd = 'docker exec rag-mysql mysqldump -uroot -prootpass --databases rag --single-transaction --default-character-set=utf8mb4 > "' + $sqlFile + '"'
cmd.exe /c $cmd
if ($LASTEXITCODE -ne 0) { throw "mysqldump 失败" }

Write-Host "[2/4] Chroma 卷 -> chroma.tgz"
& docker run --rm --user 0 --entrypoint sh `
    -v "rag-chroma-data:/data:ro" -v "${DestPosix}:/backup" `
    chromadb/chroma:1.5.9 `
    -c "cd /data && tar czf /backup/chroma.tgz ."
if ($LASTEXITCODE -ne 0) { throw "Chroma 备份失败" }

Write-Host "[3/4] MinIO 数据 -> minio-uploads/ + minio-exports/"
& docker run --rm --user 0 --entrypoint sh `
    -v "rag-minio-data:/data:ro" -v "${DestPosix}:/backup" `
    bitnamilegacy/minio:latest `
    -c "rm -rf /backup/minio-uploads /backup/minio-exports && mkdir -p /backup/minio-uploads /backup/minio-exports && if [ -d /data/rag-uploads ]; then cp -a /data/rag-uploads/. /backup/minio-uploads/; fi && if [ -d /data/rag-exports ]; then cp -a /data/rag-exports/. /backup/minio-exports/; fi"
if ($LASTEXITCODE -ne 0) { throw "MinIO 备份失败" }

Write-Host "[4/4] data/uploads -> uploads.tgz"
$uploads = Join-Path $Root "data\uploads"
if (-not (Test-Path $uploads)) { New-Item -ItemType Directory -Force -Path $uploads | Out-Null }
& tar -czf (Join-Path $Dest "uploads.tgz") -C $Root "data/uploads"
if ($LASTEXITCODE -ne 0) { throw "uploads 备份失败" }

$meta = @(
    "date=$Date",
    "created_at=$((Get-Date).ToString('o'))",
    "mysql=mysql.sql",
    "chroma=chroma.tgz",
    "minio-uploads=minio-uploads/",
    "minio-exports=minio-exports/",
    "uploads=uploads.tgz"
)
[IO.File]::WriteAllLines((Join-Path $Dest "meta.txt"), $meta, [Text.UTF8Encoding]::new($false))
Write-Host "[ok] 备份完成：$Dest"

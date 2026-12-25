param(
    [switch]$SkipBuild,
    [switch]$RefreshEnv
)

# 一键启动 RAG 阶段三全栈（桥接网络 + 宿主端口；数据卷持久化）。
# 用法：pwsh -File deploy/run/start.ps1
# 说明：脚本幂等，会先删除同名容器（不删数据卷）再按依赖顺序启动。

$ErrorActionPreference = "Continue"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$RootPosix = $Root -replace "\\", "/"
$EnvDir = Join-Path $Root "deploy\env"
Push-Location $Root
try {
foreach ($name in @("backend", "frontend", "retrieval")) {
    $file = Join-Path $EnvDir "$name.env"
    $example = Join-Path $EnvDir "$name.env.example"
    if ($RefreshEnv -or -not (Test-Path $file)) {
        if (-not (Test-Path $example)) { throw "缺少环境变量模板：$example" }
        Copy-Item $example $file -Force
        $content = [IO.File]::ReadAllText($file, [Text.Encoding]::UTF8)
        if ($name -eq "backend") {
            $content = $content.Replace("change-me-mysql-password", "ragpass")
            $content = $content.Replace("change-me-s3-access-key", "ragadmin")
            $content = $content.Replace("change-me-s3-secret-key", "ragsecret")
            $content = $content.Replace("change-me-ldap-password", "admin")
            $content = $content.Replace("change-me-llm-api-key", "")
            $content = $content.Replace("change-me-to-a-32-byte-random-string", "0123456789abcdef0123456789abcdef")
            $content = $content.Replace("change-me-totp-encryption-key", "bTYKxQ0k9TBu51J3LabbK7ik-bx1NqAY1AP-N29hcg0=")
            $content = $content.Replace("change-me-retrieval-token", "dev-retrieval-token-0123456789abcdef")
            $content = $content -replace "(?m)^DB_BACKEND=.*$", "DB_BACKEND=mysql"
            $content = $content -replace "(?m)^STORAGE_BACKEND=.*$", "STORAGE_BACKEND=s3"
            $content = $content -replace "(?m)^AUTH_MODE=.*$", "AUTH_MODE=ldap"
            $content = $content -replace "(?m)^FORCE_MOCK=.*$", "FORCE_MOCK=true"
            $content = $content -replace "(?m)^MCP_FALLBACK_LOCAL=.*$", "MCP_FALLBACK_LOCAL=0"
            $content = $content -replace "(?m)^CORS_ORIGINS=.*$", "CORS_ORIGINS=http://localhost:8080,http://127.0.0.1:8080,http://localhost:5173"
        }
        elseif ($name -eq "retrieval") {
            $content = $content.Replace("change-me-retrieval-token", "dev-retrieval-token-0123456789abcdef")
            $content = $content.Replace("change-me-minio-access-key", "ragadmin")
            $content = $content.Replace("change-me-minio-secret-key", "ragsecret")
            $content = $content -replace "(?m)^CHROMA_PORT=.*$", "CHROMA_PORT=18010"
            $content = $content -replace "(?m)^MINIO_ENDPOINT=.*$", "MINIO_ENDPOINT=host.docker.internal:9100"
            $content = $content -replace "(?m)^MINIO_ACCESS_KEY=.*$", "MINIO_ACCESS_KEY=ragadmin"
            $content = $content -replace "(?m)^MINIO_SECRET_KEY=.*$", "MINIO_SECRET_KEY=ragsecret"
        }
        [IO.File]::WriteAllText($file, $content, [Text.UTF8Encoding]::new($false))
        Write-Host "[env] 已从模板生成 $file（本地演示默认值，生产请替换密钥）"
    }
    $check = Get-Content $file -Encoding UTF8 | Where-Object { $_ -notmatch '^\s*#' -and $_ -match 'change-me' }
    if ($check) { throw "$file 仍有 change-me 占位符：$($check -join '; ')" }
}

$BackendEnv = Join-Path $EnvDir "backend.env"
$FrontendEnv = Join-Path $EnvDir "frontend.env"
$RetrievalEnv = Join-Path $EnvDir "retrieval.env"

function Invoke-Docker {
    param([Parameter(Mandatory = $true)][string[]]$DockerArgs, [switch]$AllowFail)
    & docker @DockerArgs
    if (-not $AllowFail -and $LASTEXITCODE -ne 0) {
        throw "docker 命令失败（exit $LASTEXITCODE）：docker $($DockerArgs -join ' ')"
    }
}

function Test-ImageExists {
    param([string]$Image)
    & cmd /c "docker image inspect $Image >nul 2>&1"
    return ($LASTEXITCODE -eq 0)
}

function Ensure-Image {
    param([string]$Image)
    if (-not (Test-ImageExists $Image)) {
        Write-Host "[pull] $Image"
        Invoke-Docker -DockerArgs @("pull", $Image)
    }
}

function Wait-Http {
    param([string]$Url, [string]$Label, [int]$TimeoutSec = 120, [string]$Container = "")
    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    while ((Get-Date) -lt $deadline) {
        try {
            $resp = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 4 -ErrorAction Stop
            if ($resp.StatusCode -ge 200 -and $resp.StatusCode -lt 400) { return }
        }
        catch { }
        Start-Sleep -Seconds 2
    }
    if ($Container) {
        & docker logs --tail 50 $Container 2>&1 | ForEach-Object { Write-Host "  [logs] $_" }
    }
    throw "超时（${TimeoutSec}s）：$Label 未就绪（$Url）"
}

function Wait-MySql {
    param([int]$TimeoutSec = 120)
    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    while ((Get-Date) -lt $deadline) {
        & docker exec rag-mysql mysqladmin ping -h 127.0.0.1 -uroot -prootpass --silent *> $null
        if ($LASTEXITCODE -eq 0) { return }
        Start-Sleep -Seconds 2
    }
    & docker logs --tail 50 rag-mysql 2>&1 | ForEach-Object { Write-Host "  [logs] $_" }
    throw "超时（${TimeoutSec}s）：MySQL 未就绪"
}

function Wait-Redis {
    param([int]$TimeoutSec = 120)
    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    while ((Get-Date) -lt $deadline) {
        $pong = (& docker exec rag-redis redis-cli ping 2>$null)
        if ($LASTEXITCODE -eq 0 -and $pong -match "PONG") { return }
        Start-Sleep -Seconds 1
    }
    & docker logs --tail 50 rag-redis 2>&1 | ForEach-Object { Write-Host "  [logs] $_" }
    throw "超时（${TimeoutSec}s）：Redis 未就绪"
}

function Wait-Ldap {
    param([int]$TimeoutSec = 120)
    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    while ((Get-Date) -lt $deadline) {
        & docker exec rag-ldap ldapsearch -x -H ldap://localhost:389 -D "cn=admin,dc=example,dc=com" -w admin -b "dc=example,dc=com" "(uid=zhangsan)" dn *> $null
        if ($LASTEXITCODE -eq 0) { return }
        Start-Sleep -Seconds 2
    }
    & docker logs --tail 50 rag-ldap 2>&1 | ForEach-Object { Write-Host "  [logs] $_" }
    throw "超时（${TimeoutSec}s）：LDAP 未就绪"
}

$AllContainers = @("rag-frontend", "rag-backend", "rag-retrieval", "rag-ldap", "rag-chroma", "rag-minio", "rag-redis", "rag-mysql")
foreach ($name in $AllContainers) {
    & docker rm -f $name *> $null
}

New-Item -ItemType Directory -Force -Path (Join-Path $Root "data\uploads") | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $Root "data\audit") | Out-Null

if (-not $SkipBuild) {
    Write-Host "[build] 构建 rag-backend:3.0  rag-retrieval:1.0  rag-frontend:3.0"
    Invoke-Docker -DockerArgs @("build", "--progress=plain", "-f", "deploy/backend.Dockerfile", "-t", "rag-backend:3.0", ".")
    Invoke-Docker -DockerArgs @("build", "--progress=plain", "-f", "deploy/retrieval.Dockerfile", "-t", "rag-retrieval:1.0", ".")
    Invoke-Docker -DockerArgs @("build", "--progress=plain", "-f", "deploy/frontend.Dockerfile", "-t", "rag-frontend:3.0", ".")
}
else {
    foreach ($img in @("rag-backend:3.0", "rag-retrieval:1.0", "rag-frontend:3.0")) {
        if (-not (Test-ImageExists $img)) { throw "跳过构建但镜像不存在：$img" }
    }
}

foreach ($img in @("mysql:8.4", "redis:7", "bitnamilegacy/minio:latest", "chromadb/chroma:1.5.9", "osixia/openldap:1.5.0")) {
    Ensure-Image $img
}

foreach ($vol in @("rag-mysql-data", "rag-redis-data", "rag-minio-data", "rag-chroma-data")) {
    Invoke-Docker -DockerArgs @("volume", "create", $vol)
}

Write-Host "[start] 数据容器"
Invoke-Docker -DockerArgs @("run", "-d", "--name", "rag-mysql", "--restart", "unless-stopped",
    "--health-cmd", "mysqladmin ping -h 127.0.0.1 -uroot -prootpass --silent",
    "--health-interval", "10s", "--health-timeout", "5s", "--health-retries", "10", "--health-start-period", "20s",
    "-p", "3310:3306",
    "-v", "${RootPosix}/deploy/mysql/init:/docker-entrypoint-initdb.d:ro",
    "-v", "rag-mysql-data:/var/lib/mysql",
    "-e", "MYSQL_ROOT_PASSWORD=rootpass", "-e", "MYSQL_DATABASE=rag",
    "-e", "MYSQL_USER=rag", "-e", "MYSQL_PASSWORD=ragpass",
    "mysql:8.4")

Invoke-Docker -DockerArgs @("run", "-d", "--name", "rag-redis", "--restart", "unless-stopped",
    "--health-cmd", "redis-cli ping",
    "--health-interval", "10s", "--health-timeout", "5s", "--health-retries", "10", "--health-start-period", "10s",
    "-p", "6379:6379", "-v", "rag-redis-data:/data",
    "redis:7", "redis-server", "--appendonly", "yes")

Invoke-Docker -DockerArgs @("run", "-d", "--name", "rag-minio", "--restart", "unless-stopped",
    "--health-cmd", "curl -fsS http://127.0.0.1:9000/minio/health/live",
    "--health-interval", "10s", "--health-timeout", "5s", "--health-retries", "10", "--health-start-period", "20s",
    "-p", "9100:9000", "-p", "9101:9001",
    "-v", "rag-minio-data:/bitnami/minio/data",
    "-e", "MINIO_ROOT_USER=ragadmin", "-e", "MINIO_ROOT_PASSWORD=ragsecret",
    "bitnamilegacy/minio:latest")

Invoke-Docker -DockerArgs @("run", "-d", "--name", "rag-chroma", "--restart", "unless-stopped",
    "--health-cmd", "bash -c 'exec 3<>/dev/tcp/127.0.0.1/8000; echo R0VUIC9hcGkvdjIvaGVhcnRiZWF0IEhUVFAvMS4wDQpIb3N0OiBsb2NhbGhvc3QNCkNvbm5lY3Rpb246IGNsb3NlDQoNCg== | base64 -d >&3; grep -q 200 <&3'",
    "--health-interval", "10s", "--health-timeout", "5s", "--health-retries", "10", "--health-start-period", "30s",
    "-p", "18010:8000", "-v", "rag-chroma-data:/data",
    "chromadb/chroma:1.5.9")

Invoke-Docker -DockerArgs @("run", "-d", "--name", "rag-ldap", "--restart", "unless-stopped",
    "--health-cmd", "ldapsearch -x -H ldap://localhost:389 -D cn=admin,dc=example,dc=com -w admin -b dc=example,dc=com dn | grep -q dn",
    "--health-interval", "10s", "--health-timeout", "5s", "--health-retries", "10", "--health-start-period", "20s",
    "-p", "3890:389",
    "-v", "${RootPosix}/deploy/ldap:/container/service/slapd/assets/config/bootstrap/ldif/custom:ro",
    "-e", "LDAP_ORGANISATION=Example", "-e", "LDAP_DOMAIN=example.com",
    "-e", "LDAP_ADMIN_PASSWORD=admin", "-e", "LDAP_TLS=false",
    "osixia/openldap:1.5.0", "--copy-service", "--loglevel", "info")

Wait-MySql
Wait-Redis
Wait-Http -Url "http://localhost:9100/minio/health/live" -Label "MinIO" -Container "rag-minio"
Wait-Http -Url "http://localhost:18010/api/v2/heartbeat" -Label "Chroma" -Container "rag-chroma"
Wait-Ldap

Write-Host "[init] 创建 MinIO buckets"
& docker exec rag-minio sh -c "/opt/bitnami/minio-client/bin/mc alias set local http://127.0.0.1:9000 ragadmin ragsecret >/dev/null && /opt/bitnami/minio-client/bin/mc mb --ignore-existing local/rag-uploads >/dev/null && /opt/bitnami/minio-client/bin/mc mb --ignore-existing local/rag-exports >/dev/null"
if ($LASTEXITCODE -ne 0) { throw "MinIO bucket 初始化失败" }

Write-Host "[start] 应用容器"
Invoke-Docker -DockerArgs @("run", "-d", "--name", "rag-retrieval", "--restart", "unless-stopped",
    "--add-host", "host.docker.internal:host-gateway",
    "--env-file", $RetrievalEnv,
    "-p", "8100:8100",
    "-v", "${RootPosix}/docs/knowledge_base:/kb:ro",
    "-v", "${RootPosix}/docs/skills:/skills:ro",
    "-v", "${RootPosix}/data/uploads:/app/data/uploads:ro",
    "-e", "RETRIEVAL_ALLOWED_ROOTS=/app:/app/data/uploads:/kb:/skills",
    "rag-retrieval:1.0")

Wait-Http -Url "http://localhost:8100/health" -Label "rag-retrieval" -Container "rag-retrieval"

Invoke-Docker -DockerArgs @("run", "-d", "--name", "rag-backend", "--restart", "unless-stopped",
    "--add-host", "host.docker.internal:host-gateway",
    "--env-file", $BackendEnv,
    "-p", "8002:8000",
    "-e", "APP_DATA_DIR=/app/data",
    "-e", "CONTAINER_NAME=rag-backend",
    "-v", "${RootPosix}/data/uploads:/app/data/uploads",
    "-v", "${RootPosix}/data/audit:/app/data/audit",
    "-v", "${RootPosix}/docs/knowledge_base:/app/docs/knowledge_base:ro",
    "-v", "${RootPosix}/docs/skills:/app/docs/skills:ro",
    "rag-backend:3.0")

Wait-Http -Url "http://localhost:8002/health" -Label "rag-backend" -Container "rag-backend"

Invoke-Docker -DockerArgs @("run", "-d", "--name", "rag-frontend", "--restart", "unless-stopped",
    "--health-cmd", "wget -q -O /dev/null http://127.0.0.1/",
    "--health-interval", "10s", "--health-timeout", "5s", "--health-retries", "10", "--health-start-period", "10s",
    "--add-host", "host.docker.internal:host-gateway",
    "--env-file", $FrontendEnv,
    "-p", "8080:80",
    "rag-frontend:3.0")

Wait-Http -Url "http://localhost:8080/" -Label "rag-frontend" -Container "rag-frontend"

Write-Host ""
Write-Host "[ok] 全栈已启动：http://localhost:8080"
Write-Host "     backend http://localhost:8002/health  retrieval http://localhost:8100/health"
Write-Host "     MySQL 3310  Redis 6379  MinIO 9100/9101  Chroma 18010  LDAP 3890"
Write-Host "     演示账号：zhangsan/lisi/wangwu  密码 Passw0rd!  首次登录需绑定 TOTP"
}
finally {
    Pop-Location
}

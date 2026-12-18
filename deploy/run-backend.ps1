# 一键构建 + 启动后端容器
# 必须用 PowerShell 执行（Git Bash 会把 -e 的 /app/data 等路径做 MSYS 转换，导致 APP_DATA_DIR 被改写成 Windows 路径）
# 用法：
#   Copy-Item deploy/env/backend.env.example deploy/env/backend.env
#   # 按部署环境修改 backend.env，替换所有 change-me 占位符
#   powershell -ExecutionPolicy Bypass -File deploy/run-backend.ps1
#   powershell -ExecutionPolicy Bypass -File deploy/run-backend.ps1 -EnvFile deploy/env/backend.env

param(
  [string]$EnvFile = "deploy/env/backend.env"
)

$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")

if (-not (Test-Path -LiteralPath $EnvFile)) {
  throw "缺少环境文件 $EnvFile；请先复制 deploy/env/backend.env.example 并替换 change-me 占位符"
}
if (Select-String -Path $EnvFile -Pattern 'change-me' -Quiet) {
  throw "$EnvFile 中仍有 change-me 占位符，请先替换为真实配置值"
}

Write-Host "[1/2] 构建镜像 rag-backend:3.0 ..."
docker build -f deploy/backend.Dockerfile -t rag-backend:3.0 .
if ($LASTEXITCODE -ne 0) { throw "docker build 失败" }

Write-Host "[2/2] 重建容器 rag-backend-full ..."
docker rm -f rag-backend-full 2>$null | Out-Null

# 密钥与数据库口令只从环境文件注入，不在脚本里写死示例值。
docker run -d --name rag-backend-full -p 8002:8000 --env-file $EnvFile rag-backend:3.0
if ($LASTEXITCODE -ne 0) { throw "docker run 失败" }

Write-Host "启动完成，等待健康检查 ..."
Start-Sleep -Seconds 20
docker ps --filter name=rag-backend-full --format "{{.Names}}  {{.Status}}"

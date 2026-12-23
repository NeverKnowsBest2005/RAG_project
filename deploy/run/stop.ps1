param(
    [switch]$Remove
)

$ErrorActionPreference = "Stop"
$Names = @("rag-frontend", "rag-backend", "rag-retrieval", "rag-ldap", "rag-chroma", "rag-minio", "rag-redis", "rag-mysql")
if ($Remove) {
    foreach ($name in $Names) {
        & docker rm -f $name *> $null
    }
    Write-Host "[stop] 已停止并删除 8 个容器（数据卷保留）"
}
else {
    foreach ($name in $Names) {
        & docker stop $name *> $null
    }
    Write-Host "[stop] 已停止容器（数据卷与容器保留；再次 start.ps1 会重建容器并保留卷数据）"
}

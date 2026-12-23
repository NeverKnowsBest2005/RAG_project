param(
    [string]$Name = "",
    [int]$Tail = 100,
    [switch]$Follow
)

$ErrorActionPreference = "Stop"
$Names = @("rag-frontend", "rag-backend", "rag-retrieval", "rag-ldap", "rag-chroma", "rag-minio", "rag-redis", "rag-mysql")
if ($Name) {
    $Names = @($Name)
}
foreach ($item in $Names) {
    Write-Host "===== $item (tail $Tail) ====="
    if ($Follow) {
        & docker logs --tail $Tail -f $item
    }
    else {
        & docker logs --tail $Tail $item 2>&1
    }
}

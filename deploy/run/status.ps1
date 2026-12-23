$ErrorActionPreference = "Continue"
$Names = @("rag-mysql", "rag-redis", "rag-minio", "rag-chroma", "rag-ldap", "rag-retrieval", "rag-backend", "rag-frontend")
Write-Host "容器状态："
& docker ps -a --filter "name=rag-" --format "table {{.Names}}\t{{.Status}}\t{{.Ports}}"

Write-Host ""
$Urls = [ordered]@{
    "frontend"  = "http://localhost:8080/"
    "backend"   = "http://localhost:8002/health"
    "retrieval" = "http://localhost:8100/health"
    "minio"     = "http://localhost:9100/minio/health/live"
    "chroma"    = "http://localhost:18010/api/v2/heartbeat"
}
foreach ($key in $Urls.Keys) {
    try {
        $resp = Invoke-WebRequest -Uri $Urls[$key] -UseBasicParsing -TimeoutSec 4 -ErrorAction Stop
        Write-Host ("{0,-10} HTTP {1}" -f $key, $resp.StatusCode)
        if ($key -eq "backend") {
            try {
                $json = $resp.Content | ConvertFrom-Json
                Write-Host ("            overall={0}  contract_version={1}  cache={2}  retrieval={3}" -f $json.status, $json.contract_version, $json.cache.status, $json.retrieval.status)
            }
            catch { }
        }
    }
    catch {
        Write-Host ("{0,-10} 未就绪" -f $key)
    }
}

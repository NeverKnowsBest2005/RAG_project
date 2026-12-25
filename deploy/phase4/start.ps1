param([switch]$Build, [switch]$Seed, [switch]$LocalModel)
$ErrorActionPreference = 'Stop'
Push-Location (Join-Path $PSScriptRoot '../..')
function Invoke-Stack {
    $files = @('-f', 'compose.yaml')
    if ($LocalModel) { $files += @('-f', 'compose.local.yaml') }
    docker compose --env-file .env.phase4 @files @args
    if ($LASTEXITCODE -ne 0) { throw "Compose failed: $args" }
}
try {
    if (!(Test-Path backend/.env -PathType Leaf)) {
        throw 'Create backend/.env from backend/.env.example before starting.'
    }
    if (!(Test-Path .env.phase4)) {
        $lines = foreach ($key in 'DB_PASS','ROOT_PASS','STORE_PASS','SEARCH_TOKEN') {
            "$key=" + [guid]::NewGuid().ToString('N')
        }
        Set-Content .env.phase4 $lines -Encoding ascii
    }
    if (!(Test-Path .env.portainer)) {
        Set-Content .env.portainer ([guid]::NewGuid().ToString('N')) -NoNewline -Encoding ascii
    }
    if ($Build) { Invoke-Stack build backend retrieval frontend }
    Invoke-Stack run --rm model-init
    Invoke-Stack up -d --wait --wait-timeout 180
    if ($Seed) {
        Invoke-Stack cp scripts/repopulate_chroma.py backend:/tmp/seed.py
        Invoke-Stack exec -T backend python /tmp/seed.py --skip-retired --kb-id default --out /tmp/seed.json
    }
    Invoke-Stack ps
} finally { Pop-Location }

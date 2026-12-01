# Script chạy curl.exe chứng minh đầy đủ 4 lớp bảo vệ của Bài tập 2 (UET-Connect API)
param(
    [int]$Port = 5060
)

$ErrorActionPreference = "Stop"
$RepoRoot = Resolve-Path (Join-Path $PSScriptRoot "..\..")
$PythonExe = Join-Path $RepoRoot "W10\.venv\Scripts\python.exe"
$AppPath = Join-Path $PSScriptRoot "app.py"

$env:JWT_SECRET = "w10-bt2-uet-connect-jwt-secret-hs256-2026!!"
if (-not $env:DATABASE_URL) {
    $env:DATABASE_URL = Join-Path $PSScriptRoot "uet_connect_demo.db"
}

$ServerProc = Start-Process -FilePath $PythonExe -ArgumentList $AppPath -WindowStyle Hidden -PassThru
Start-Sleep -Seconds 2

try {
    $BaseUrl = "http://127.0.0.1:$Port"

    Write-Host "=================================================================="
    Write-Host "[LOP 1] Flask-Talisman: Ep HTTP -> HTTPS (302) & Security Headers"
    Write-Host "=================================================================="
    '{"email":"an@vnu.edu.vn","password":"Password123!"}' | curl.exe -i -sS -X POST "$BaseUrl/auth/login" -H "Content-Type: application/json" -d "@-"

    Write-Host "`n=================================================================="
    Write-Host "[LOP 2] Auth JWT + CRUD + Chong BOLA (401 / 200 / 201 / 403)"
    Write-Host "=================================================================="
    $LoginAn = '{"email":"an@vnu.edu.vn","password":"Password123!"}' | curl.exe -sS -X POST "$BaseUrl/auth/login" -H "X-Forwarded-Proto: https" -H "Content-Type: application/json" -d "@-" | ConvertFrom-Json
    $LoginBinh = '{"email":"binh@vnu.edu.vn","password":"Password123!"}' | curl.exe -sS -X POST "$BaseUrl/auth/login" -H "X-Forwarded-Proto: https" -H "Content-Type: application/json" -d "@-" | ConvertFrom-Json
    $TokAn = $LoginAn.access_token
    $TokBinh = $LoginBinh.access_token

    Write-Host "--- An tao bai viet rieng tu (201 Created) ---"
    $CreatedJson = '{"title":"Tai lieu mat W10","content":"Chi An va Admin doc duoc","is_private":true}' | curl.exe -sS -X POST "$BaseUrl/posts" -H "X-Forwarded-Proto: https" -H "Authorization: Bearer $TokAn" -H "Content-Type: application/json" -d "@-"
    Write-Host $CreatedJson
    $PostId = ($CreatedJson | ConvertFrom-Json).id

    Write-Host "`n--- Binh co doc bai rieng tu cua An -> Bi chan BOLA (403 Forbidden) ---"
    curl.exe -i -sS -X GET "$BaseUrl/posts/$PostId" -H "X-Forwarded-Proto: https" -H "Authorization: Bearer $TokBinh"

    Write-Host "`n=================================================================="
    Write-Host "[LOP 3] Input Validation & Chong Mass Assignment (400 Bad Request)"
    Write-Host "=================================================================="
    '{"title":"Gia mao","content":"Chen author_id","author_id":"99"}' | curl.exe -i -sS -X POST "$BaseUrl/posts" -H "X-Forwarded-Proto: https" -H "Authorization: Bearer $TokAn" -H "Content-Type: application/json" -d "@-"

    Write-Host "`n=================================================================="
    Write-Host "[LOP 4] Flask-Limiter: Chong Brute-force /auth/login (429)"
    Write-Host "=================================================================="
    # Da dung 2 lan login o tren (An + Binh), gui them 3 lan sai de cham nguong 5/minute
    1..3 | ForEach-Object {
        $Code = '{"email":"an@vnu.edu.vn","password":"WrongPassword99"}' | curl.exe -sS -o NUL -w "%{http_code}" -X POST "$BaseUrl/auth/login" -H "X-Forwarded-Proto: https" -H "Content-Type: application/json" -d "@-"
        Write-Host "Lan thu sai thu $_ (tong $(2 + $_)/5) -> HTTP $Code"
    }
    Write-Host "--- Request vuot nguong 5/minute tren cung IP -> 429 Too Many Requests ---"
    '{"email":"an@vnu.edu.vn","password":"WrongPassword99"}' | curl.exe -i -sS -X POST "$BaseUrl/auth/login" -H "X-Forwarded-Proto: https" -H "Content-Type: application/json" -d "@-"
}
finally {
    Stop-Process -Id $ServerProc.Id -Force -ErrorAction SilentlyContinue
}

$ErrorActionPreference = "Continue"
$scriptDir = (Get-Location).Path
$appPy = Join-Path $scriptDir "pdf_to_txt_app.py"

if (-not (Test-Path $appPy)) {
    Write-Host "[오류] 압축을 먼저 폴더에 모두 푼 뒤 실행해 주세요." -ForegroundColor Red
    Read-Host "엔터를 눌러 닫기"
    exit 1
}

function Find-RealPython {
    $candidates = @()

    $pyLauncher = Get-Command py -ErrorAction SilentlyContinue
    if ($pyLauncher) {
        try {
            $exe = & $pyLauncher.Source -3 -c "import sys; print(sys.executable)" 2>$null
            if ($LASTEXITCODE -eq 0 -and $exe -and (Test-Path $exe.Trim())) {
                return $exe.Trim()
            }
        } catch {}
    }

    foreach ($cmdName in @("python", "python3")) {
        $cmds = Get-Command $cmdName -All -ErrorAction SilentlyContinue
        foreach ($c in $cmds) {
            if ($c.Source -and ($c.Source -notlike "*\WindowsApps\*")) {
                $candidates += $c.Source
            }
        }
    }

    $searchPatterns = @(
        "$env:LOCALAPPDATA\Python\bin\python.exe",
        "$env:LOCALAPPDATA\Python\pythoncore-*\python.exe",
        "$env:LOCALAPPDATA\Programs\Python\Python3*\python.exe",
        "C:\Python3*\python.exe",
        "C:\Program Files\Python3*\python.exe",
        "$env:USERPROFILE\anaconda3\python.exe",
        "$env:USERPROFILE\miniconda3\python.exe"
    )
    foreach ($pat in $searchPatterns) {
        $found = Get-Item $pat -ErrorAction SilentlyContinue | Sort-Object FullName -Descending
        foreach ($item in $found) {
            $candidates += $item.FullName
        }
    }

    foreach ($cand in ($candidates | Select-Object -Unique)) {
        if (-not (Test-Path $cand)) { continue }
        try {
            $out = & $cand -c "import sys; print(sys.executable)" 2>$null
            if ($LASTEXITCODE -eq 0 -and $out -and ($out.Trim() -notlike "*\WindowsApps\*")) {
                return $out.Trim()
            }
        } catch {}
    }
    return $null
}

$realPy = Find-RealPython
if (-not $realPy) {
    Write-Host "[오류] 설치된 Python을 찾지 못했습니다." -ForegroundColor Red
    Read-Host "엔터를 눌러 닫기"
    exit 1
}

& $realPy -c "import pymupdf" 2>$null
if ($LASTEXITCODE -ne 0) { & $realPy -c "import fitz" 2>$null }
if ($LASTEXITCODE -ne 0) {
    Write-Host "최초 1회 필수 라이브러리(pymupdf)를 설치합니다..." -ForegroundColor Cyan
    & $realPy -m pip install --upgrade pymupdf
}

& $realPy -c "import tkinterdnd2" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "드래그 앤 드롭 지원 라이브러리(tkinterdnd2)를 설치합니다..." -ForegroundColor Cyan
    & $realPy -m pip install --upgrade tkinterdnd2 2>$null
}

$pyDir = Split-Path -Parent $realPy
$pywExe = Join-Path $pyDir "pythonw.exe"
if (-not (Test-Path $pywExe)) { $pywExe = $realPy }

Start-Process -FilePath $pywExe -ArgumentList "`"$appPy`"" -WorkingDirectory $scriptDir

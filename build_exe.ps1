$ErrorActionPreference = "Continue"
$scriptDir = (Get-Location).Path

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
        "$env:LOCALAPPDATA\Programs\Python\Python3*\python.exe",
        "$env:LOCALAPPDATA\Python\pythoncore-*\python.exe",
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

Write-Host "[1/3] 필수 패키지(pymupdf, tkinterdnd2, pyinstaller) 설치 중..." -ForegroundColor Cyan
& $realPy -m pip install --upgrade pymupdf "pdfplumber>=0.11,<0.12" "pypdfium2>=5.13,<6" numpy opencv-python-headless tkinterdnd2 pyinstaller

$extraArgs = @()
& $realPy -c "import tkinterdnd2" 2>$null
if ($LASTEXITCODE -eq 0) {
    $extraArgs += "--collect-all"
    $extraArgs += "tkinterdnd2"
}

Write-Host "[2/3] 독립 실행 프로그램(PDF_MD_변환기_v7.exe) 빌드 중... (약 30초~1분 소요)" -ForegroundColor Cyan
& $realPy -m PyInstaller --noconfirm --onefile --windowed --icon="app_icon.ico" --add-data "app_icon.ico;." --add-data "ocr.ps1;." --collect-all pypdfium2_raw --collect-all pdfplumber @extraArgs --name "PDF_MD_변환기_v7" "pdf_to_txt_app.py"

$builtExe = Join-Path $scriptDir "dist\PDF_MD_변환기_v7.exe"
$finalExe = Join-Path $scriptDir "PDF_MD_변환기_v7.exe"
if (Test-Path $builtExe) {
    Copy-Item $builtExe $finalExe -Force
    Write-Host ""
    Write-Host "[3/3] 빌드 완료! 'PDF_MD_변환기_v7.exe'가 생성되었습니다." -ForegroundColor Green
    Start-Process explorer.exe "/select,`"$finalExe`""
} else {
    Write-Host "[오류] EXE 파일 생성에 실패했습니다. 위 메시지를 확인해 주세요." -ForegroundColor Red
}
Read-Host "엔터를 눌러 창을 닫으세요"


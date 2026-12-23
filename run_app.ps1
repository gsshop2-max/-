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

$realPy = Join-Path $PSScriptRoot ".paddle\Scripts\python.exe"
if (Test-Path -LiteralPath $realPy) {
    # Older OCR-only environments may lack the GUI and PDF dependencies.
    & $realPy -c "import fitz, pdfplumber, numpy, tkinterdnd2; from pypdfium2 import PdfTextObj" 2>$null
    if ($LASTEXITCODE -ne 0) { $realPy = Find-RealPython }
} else {
    $realPy = Find-RealPython
}
if (-not $realPy) {
    Write-Host "[오류] 설치된 Python을 찾지 못했습니다." -ForegroundColor Red
    Read-Host "엔터를 눌러 닫기"
    exit 1
}

& $realPy -c "import fitz, pdfplumber, numpy, cv2; from pypdfium2 import PdfTextObj; from importlib.metadata import version; assert (5,13) <= tuple(map(int,version('pypdfium2').split('.')[:2])) < (6,0)" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "최초 1회 필수 라이브러리(pymupdf)를 설치합니다..." -ForegroundColor Cyan
    & $realPy -m pip install --upgrade pymupdf "pdfplumber>=0.11,<0.12" "pypdfium2>=5.13,<6" numpy opencv-python-headless
}

& $realPy -c "import fitz, pdfplumber, numpy, cv2; from pypdfium2 import PdfTextObj; from importlib.metadata import version; assert (5,13) <= tuple(map(int,version('pypdfium2').split('.')[:2])) < (6,0)" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "[오류] 변환 라이브러리를 설치하지 못했습니다. 설치 로그와 인터넷 연결을 확인해 주세요."
    exit 1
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


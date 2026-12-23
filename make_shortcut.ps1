$ErrorActionPreference = "Continue"
$scriptDir = (Get-Location).Path
$desktop = [Environment]::GetFolderPath("Desktop")
$shortcutPath = Join-Path $desktop "PDF-Markdown 변환기 v7.lnk"
$icoPath = Join-Path $scriptDir "app_icon.ico"
$appPy = Join-Path $scriptDir "pdf_to_txt_app.py"

Write-Host "=== PDF-Markdown 변환기 v7 바탕화면 아이콘 생성 ===" -ForegroundColor Cyan
Write-Host "작업 폴더: $scriptDir"

if (-not (Test-Path $appPy)) {
    Write-Host "[오류] pdf_to_txt_app.py 파일을 찾을 수 없습니다." -ForegroundColor Red
    Write-Host "ZIP 압축을 먼저 폴더에 모두 푼 뒤 실행해 주세요." -ForegroundColor Yellow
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
    Write-Host "https://www.python.org/downloads/ 에서 Python을 설치할 때 'Add python.exe to PATH'를 체크해 주세요." -ForegroundColor Yellow
    Read-Host "엔터를 눌러 닫기"
    exit 1
}

Write-Host "발견된 Python: $realPy" -ForegroundColor Gray

& $realPy -c "import fitz, pdfplumber, numpy, cv2; from pypdfium2 import PdfTextObj; from importlib.metadata import version; assert (5,13) <= tuple(map(int,version('pypdfium2').split('.')[:2])) < (6,0)" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "최초 1회 필수 라이브러리(pymupdf)를 설치합니다... 잠시만 기다려 주세요." -ForegroundColor Cyan
    & $realPy -m pip install --upgrade pymupdf "pdfplumber>=0.11,<0.12" "pypdfium2>=5.13,<6" numpy opencv-python-headless
    & $realPy -c "import fitz, pdfplumber, numpy, cv2; from pypdfium2 import PdfTextObj; from importlib.metadata import version; assert (5,13) <= tuple(map(int,version('pypdfium2').split('.')[:2])) < (6,0)" 2>$null
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[오류] pymupdf 설치에 실패했습니다. 인터넷 연결을 확인한 뒤 다시 시도해 주세요." -ForegroundColor Red
        Read-Host "엔터를 눌러 닫기"
        exit 1
    }
} else {
    Write-Host "필수 라이브러리(pymupdf) 확인 완료!" -ForegroundColor Green
}

& $realPy -c "import tkinterdnd2" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "드래그 앤 드롭 지원 라이브러리(tkinterdnd2)를 설치합니다..." -ForegroundColor Cyan
    & $realPy -m pip install --upgrade tkinterdnd2 2>$null
} else {
    Write-Host "드래그 앤 드롭 라이브러리(tkinterdnd2) 확인 완료!" -ForegroundColor Green
}

$pyDir = Split-Path -Parent $realPy
$pywExe = Join-Path $pyDir "pythonw.exe"
if (-not (Test-Path $pywExe)) { $pywExe = $realPy }

try {
    $shell = New-Object -ComObject WScript.Shell
    $shortcut = $shell.CreateShortcut($shortcutPath)
    $shortcut.TargetPath = $pywExe
    $shortcut.Arguments = "`"$appPy`""
    $shortcut.WorkingDirectory = $scriptDir
    if (Test-Path $icoPath) {
        $shortcut.IconLocation = "$icoPath,0"
    }
    $shortcut.Description = "PDF/TXT 일괄 변환·정리 도구 v7 (머리말 삭제·드래그앤드롭)"
    $shortcut.Save()

    Write-Host ""
    Write-Host "[완료] 바탕화면에 'PDF-Markdown 변환기' 아이콘을 생성(업데이트)했습니다!" -ForegroundColor Green
    Write-Host "아이콘 위치: $shortcutPath" -ForegroundColor Gray
    Write-Host "지금 프로그램을 바로 실행합니다..." -ForegroundColor Cyan
    Start-Process -FilePath $pywExe -ArgumentList "`"$appPy`"" -WorkingDirectory $scriptDir
} catch {
    Write-Host "[오류] 아이콘 생성 중 문제가 발생했습니다: $_" -ForegroundColor Red
    Read-Host "엔터를 눌러 닫기"
    exit 1
}

Start-Sleep -Seconds 2


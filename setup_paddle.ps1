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

$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot
$python = Find-RealPython
if (!$python) { throw "Python 3.10 이상이 필요합니다." }
& $python -m pip install --target .uvtools --upgrade uv
if ($LASTEXITCODE) { throw "uv 설치 오류" }
$uv = (Get-ChildItem .uvtools -Filter uv.exe -Recurse | Select-Object -First 1).FullName
if (!$uv) { throw "uv.exe를 찾을 수 없습니다." }
if (!(Test-Path .paddle\Scripts\python.exe)) {
    & $uv venv --python 3.12 .paddle
    if ($LASTEXITCODE) { throw "Python 3.12 환경 준비 오류" }
}
& $uv pip install --python .paddle\Scripts\python.exe paddlepaddle==3.2.2 opencv-python-headless==4.11.0.86 PyYAML==6.0.2 numpy==1.26.4 protobuf==5.29.5 httpx==0.28.1 setuptools==80.10.2 wheel pymupdf "pdfplumber>=0.11,<0.12" "pypdfium2>=5.13,<6" tkinterdnd2
if ($LASTEXITCODE) { throw "PaddleOCR 설치 오류" }
& .\.paddle\Scripts\python.exe -c "import fitz, pdfplumber, tkinterdnd2; from pypdfium2 import PdfTextObj; from paddle_worker import Engine; Engine()"
if ($LASTEXITCODE) { throw "한국어 모델을 불러올 수 없습니다." }
Write-Host "PaddleOCR 준비 완료. 1번 실행 후 Markdown에서 PaddleOCR를 선택하세요."

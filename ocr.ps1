$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Globalization.Language, Windows.Globalization, ContentType=WindowsRuntime]
$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation' + [char]96 + '1' } | Select-Object -First 1
function Receive-WinRtResult($operation, $type) {
    $task = $asTask.MakeGenericMethod($type).Invoke($null, @($operation))
    $task.Wait()
    $task.Result
}
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage([Windows.Globalization.Language]::new('ko'))
if (-not $engine) { throw 'Korean OCR language pack required' }
while ($encoded = [Console]::ReadLine()) {
    try {
        $boxes = $encoded.StartsWith("BOX ")
        if ($boxes) { $encoded = $encoded.Substring(4) }
        $path = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($encoded))
        $inputStream = [IO.File]::OpenRead($path)
        $stream = [System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($inputStream)
        $decoder = Receive-WinRtResult ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bitmap = Receive-WinRtResult ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap,Windows.Graphics.Imaging,ContentType=WindowsRuntime])
        $result = Receive-WinRtResult ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult,Windows.Foundation,ContentType=WindowsRuntime])
        $body = ($result.Lines | ForEach-Object { $_.Text }) -join [Environment]::NewLine
        if ($boxes) {
            $lines = [Collections.ArrayList]::new()
            foreach ($line in $result.Lines) {
                $words = [Collections.ArrayList]::new()
                foreach ($word in $line.Words) {
                    $r = $word.BoundingRect
                    [void]$words.Add(@($r.X,$r.Y,$r.Width,$r.Height,$word.Text))
                }
                [void]$lines.Add($words)
            }
            $body = ConvertTo-Json -InputObject $lines -Depth 6 -Compress
        }
        $reply = 'OK ' + [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($body))
    } catch { [Console]::Error.WriteLine(($_.ScriptStackTrace + $_.Exception.ToString())); $reply = 'ERROR' }
    finally { if ($bitmap) { $bitmap.Dispose() }; if ($stream) { $stream.Dispose() }; if ($inputStream) { $inputStream.Dispose() } }
    [Console]::WriteLine($reply)
}




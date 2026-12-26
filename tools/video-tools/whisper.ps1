$whisperPython = Join-Path $PSScriptRoot 'whisper-env/Scripts/python.exe'
$whisperModels = Join-Path $PSScriptRoot 'whisper-models'
$ffmpegBin = Join-Path $PSScriptRoot 'ffmpeg/bin'
$previousPath = $env:PATH

try {
    $env:PATH = "$ffmpegBin;$previousPath"
    & $whisperPython -m whisper --model large-v3-turbo --model_dir $whisperModels @args
    exit $LASTEXITCODE
}
finally {
    $env:PATH = $previousPath
}

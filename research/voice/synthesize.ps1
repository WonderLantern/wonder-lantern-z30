# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
[CmdletBinding()]
param([Parameter(Mandatory)][string]$OutputDirectory)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$prompts = Get-Content -Raw -Encoding UTF8 -LiteralPath (Join-Path $PSScriptRoot 'prompts.json') | ConvertFrom-Json
$synthType = [Windows.Media.SpeechSynthesis.SpeechSynthesizer,Windows.Media.SpeechSynthesis,ContentType=WindowsRuntime]
$streamType = [Windows.Media.SpeechSynthesis.SpeechSynthesisStream,Windows.Media.SpeechSynthesis,ContentType=WindowsRuntime]
$async = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation' + [char]96 + '1'
} | Select-Object -First 1
$convert = $async.MakeGenericMethod($streamType)
$voices = @($synthType::AllVoices | Where-Object Language -eq 'zh-CN' | Sort-Object DisplayName)
if ($voices.Count -lt 3) { throw 'Install at least three local Mandarin voices before generating the held-out split.' }
$dir = New-Item -ItemType Directory -Path $OutputDirectory
$rates = @(1.0, 0.78, 0.87, 0.95, 1.04, 1.12, 1.23, 1.32, 0.91, 1.16)
$pitches = @(1.0, 1.07, 0.93, 1.13, 0.88, 1.04, 0.94, 1.10, 1.02, 0.97)
$other = foreach ($prompt in $prompts.other) {
    if ($prompt -is [string]) { $prompt } else { $prompt.hint }
}
$items = @($prompts.shoot, $prompts.cancel) + $other
$rows = [Collections.Generic.List[object]]::new()
$synth = $synthType::new()
try {
    for ($v = 0; $v -lt $voices.Count; $v++) {
        $voice = $voices[$v]
        $synth.Voice = $voice
        $holdout = $v -eq $voices.Count - 1
        $allTexts = if ($holdout) { $items + $prompts.unseen } else { $items }
        for ($speed = 0; $speed -lt 4 * $rates.Count; $speed++) {
            $rateIndex = $speed % $rates.Count
            $pitchIndex = ($rateIndex + 3 * [Math]::Floor($speed / $rates.Count)) % $pitches.Count
            $texts = if ($speed -lt $rates.Count) { $allTexts } else { $items[0..1] }
            $synth.Options.SpeakingRate = $rates[$rateIndex]
            $synth.Options.AudioPitch = $pitches[$pitchIndex]
            $split = if ($holdout) { 'test' } elseif ($rateIndex -ge 8) { 'dev' } else { 'train' }
            for ($i = 0; $i -lt $texts.Count; $i++) {
                $name = 'v{0}-p{1:D2}-s{2:D2}.wav' -f $v, $i, $speed
                $task = $convert.Invoke($null, @($synth.SynthesizeTextToStreamAsync($texts[$i])))
                $stream = $task.GetAwaiter().GetResult()
                try {
                    $inputStream = [IO.WindowsRuntimeStreamExtensions]::AsStreamForRead($stream)
                    $out = [IO.File]::Open((Join-Path $dir.FullName $name), [IO.FileMode]::CreateNew)
                    try { $inputStream.CopyTo($out) } finally { $out.Dispose(); $inputStream.Dispose() }
                } finally { $stream.Dispose() }
                $rows.Add([pscustomobject]@{
                    file=$name
                    text=$texts[$i]
                    speaker=$voice.DisplayName
                    variant=$speed
                    split=$split
                })
            }
        }
        Write-Output ('{0} completed, {1} clips' -f $voice.DisplayName, $rows.Count)
    }
} finally { $synth.Dispose() }
$rows | Export-Csv -NoTypeInformation -Encoding UTF8 -LiteralPath (Join-Path $dir.FullName 'clips.csv')

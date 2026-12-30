# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$worker = Get-CimInstance Win32_Process -Filter 'ProcessId=7316'
if ($worker -and $worker.CommandLine -match 'train_bird_v2.py.*runs_v2/local01') {
    Wait-Process -Id 7316
}
if (Test-Path 'runs_v2/local01/full/bird_v2_results.zip') {
    python -u usb_v2_check.py
} elseif (Select-String -Path 'runs_v2/local01.err' -Pattern 'Download failed:|IncompleteRead|unexpected end of data|BadZipFile' -Quiet) {
    python -u local_v2.py --light --workers 0 --out runs_v2/local01
} else {
    throw 'Training stopped without result. See local01.err.'
}
exit $LASTEXITCODE

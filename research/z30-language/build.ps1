# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
#Requires -Version 5.1
# Build x86 tools and run only the offline tests. Never open a camera here.
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)]
    [string]$LibraryDir
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$source = (Resolve-Path -LiteralPath $LibraryDir).Path
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework\v4.0.30319\csc.exe'
if (!(Test-Path -LiteralPath $compiler -PathType Leaf)) {
    throw 'Install .NET Framework 4.x including the x86 C# compiler.'
}
$out = Join-Path $PSScriptRoot '..\..\build\z30-language'
[void][IO.Directory]::CreateDirectory($out)
$out = (Resolve-Path -LiteralPath $out).Path

# The WPD helper depends on the exact interop types in these assemblies.
$hashes = @{
    'CameraControl.Devices.dll' = '0300f76489635f2c0e773d9f42a2b935a9636a46669b3e520695dd809abd9c55'
    'PortableDeviceLib.dll' = '0f1c78601444a2529a8021c91e0c8633f8b45ff8caa498e02a97fd0ba2dd4aa1'
    'Interop.PortableDeviceApiLib.dll' = 'fddcdd50c0feb20c077f6da236a81404374f40e24989a05c0cb3f7322e0dffb8'
    'Interop.PortableDeviceTypesLib.dll' = '708efee56f0e05f91597658a07af46b3805e1d8714824c47a14d8bdb8ca16404'
}
$opts = @('/nologo', '/platform:x86', '/target:exe')
foreach ($name in $hashes.Keys) {
    $file = Join-Path $source $name
    if ((Get-FileHash -Algorithm SHA256 -LiteralPath $file).Hash -ne $hashes[$name]) {
        throw "Unexpected library version: $name"
    }
    $target = Join-Path $out $name
    Copy-Item -LiteralPath $file -Destination $target -Force
    if ((Get-FileHash -Algorithm SHA256 -LiteralPath $target).Hash -ne $hashes[$name]) {
        throw "Copy verification failed: $name"
    }
    $opts += "/reference:$target"
}
$writer = Join-Path $PSScriptRoot 'Z30AllLanguageGateWriter.cs'
$transport = Join-Path $PSScriptRoot 'FiveParameterWpd.cs'
$tests = Join-Path $PSScriptRoot 'Z30AllLanguageGateWriterLogicTests.cs'
$testExe = Join-Path $out 'LogicTests.exe'
& $compiler @opts "/out:$testExe" /main:Z30AllLanguageGateWriterLogicTests $writer $transport $tests
if ($LASTEXITCODE -ne 0) { throw 'Test build failed.' }
& $testExe
if ($LASTEXITCODE -ne 0) { throw 'Offline checks failed.' }
$exe = Join-Path $out 'Z30AllLanguageGateWriter-x86.exe'
& $compiler @opts "/out:$exe" $writer $transport
if ($LASTEXITCODE -ne 0) { throw 'Tool build failed.' }
Write-Host "Built $exe. No camera commands were sent."

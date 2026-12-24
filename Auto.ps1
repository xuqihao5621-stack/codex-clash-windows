#requires -Version 5.1
[CmdletBinding()]
param(
    [Parameter(Position=0)]
    [ValidateSet('plan','apply','check','restore')][string]$Action='plan',
    [string]$Group, [int]$Port, [string]$ClashDir, [switch]$ReplaceProxy,
    [string]$PythonExe
)
$ErrorActionPreference='Stop'
$candidates=@()
if ($PythonExe) {
    $candidates += (Get-Item -LiteralPath $PythonExe -ErrorAction Stop).FullName
} else {
    $candidates += Join-Path $env:USERPROFILE '.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe'
    foreach ($item in @(Get-Command -Name 'python.exe','python3.exe' -CommandType Application -All -ErrorAction SilentlyContinue)) {
        if ($item.Source -notlike '*\Microsoft\WindowsApps\*') { $candidates += $item.Source }
    }
}
foreach ($candidate in ($candidates | Select-Object -Unique)) {
    if (-not (Test-Path -LiteralPath $candidate -PathType Leaf)) { continue }
    & $candidate -EB -c 'import sys,importlib.util;sys.path[:1]=[];sys.exit(0 if sys.version_info>=(3,10) and importlib.util.find_spec(sys.argv[1]) else 1)' yaml
    if ($LASTEXITCODE -eq 0) {
        $params=@('-EB','-X','utf8',(Join-Path $PSScriptRoot 'files\auto.py'),$Action)
        if ($Group) { $params += "--group=$Group" }
        if ($Port) { $params += "--port=$Port" }
        if ($ClashDir) { $params += "--clash-dir=$ClashDir" }
        if ($ReplaceProxy) { $params += '--replace-proxy' }
        & $candidate @params
        exit $LASTEXITCODE
    }
}
Write-Host '未找到含 PyYAML 的 Python 3.10+。可用 -PythonExe 指定已有解释器，或按文本文档使用原有双击安装方式。'
exit 2

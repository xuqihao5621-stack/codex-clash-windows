#requires -Version 5.1
[CmdletBinding()]
param([Parameter(Mandatory=$true)][ValidateSet('Install','Restore','Check')][string]$Action)
$ErrorActionPreference = 'Stop'
$utf = New-Object System.Text.UTF8Encoding($false,$true)
$crlf = [Environment]::NewLine
$root = Join-Path $env:APPDATA 'io.github.clash-verge-rev.clash-verge-rev'
$codexRoot = if ($env:CODEX_HOME) { $env:CODEX_HOME } else { Join-Path $env:USERPROFILE '.codex' }
$js = Join-Path $root 'profiles\Script.js'
$runtime = Join-Path $root 'clash-verge.yaml'
$envFile = Join-Path $codexRoot '.env'
$store = Join-Path $codexRoot 'codex-clash-backups'
$active = Join-Path $store 'active.json'
$port = 17897
function Read-KitText([string]$Path) {
    return [IO.File]::ReadAllText($Path,$utf)
}
function Set-KitBytes([string]$Path,[byte[]]$Bytes) {
    $tmp = Join-Path ([IO.Path]::GetDirectoryName($Path)) ([IO.Path]::GetRandomFileName())
    try {
        [IO.File]::WriteAllBytes($tmp,$Bytes)
        if ([IO.File]::Exists($Path)) {
            $previousPath = $tmp + '.previous'
            [IO.File]::Replace($tmp,$Path,$previousPath)
            try { [IO.File]::Delete($previousPath) }
            catch { Write-Warning "原文件的临时副本保留在 $previousPath，请妥善保管。" }
        }
        else { [IO.File]::Move($tmp,$Path) }
    } finally { if ([IO.File]::Exists($tmp)) { [IO.File]::Delete($tmp) } }
}
function Get-KitHash([string]$Path) {
    if (-not [IO.File]::Exists($Path)) { return 'absent' }
    $sha = [Security.Cryptography.SHA256]::Create()
    try { return [BitConverter]::ToString($sha.ComputeHash([IO.File]::ReadAllBytes($Path))).Replace('-','') }
    finally { $sha.Dispose() }
}
function Confirm-KitAction([string]$Prompt) {
    if ((Read-Host "$Prompt 输入 Y 并回车继续，其他输入取消") -ine 'Y') { throw '已取消，未写入配置。' }
}
function Get-KitGroups([string]$Text) {
    $section = [regex]::Match($Text,'(?ms)^proxy-groups:\s*?\r?\n(.*?)(?=^[a-zA-Z0-9_-]+:|\z)').Groups[1].Value
    foreach ($m in [regex]::Matches($section,'(?m)^[ \t]*-[ \t]+name:[ \t]*(.+)$')) {
        $name = $m.Groups[1].Value.Trim().Trim([char[]]@(34,39))
        if ($name -and $name -notmatch '[,\r\n]' -and $name -notin @('GLOBAL','DIRECT','REJECT','PASS','COMPATIBLE')) { $name }
    }
}
function Test-KitConnection {
    if (-not (Test-Path -LiteralPath $envFile -PathType Leaf)) { throw '未找到 Codex 的 .env。' }
    $text = Read-KitText $envFile
    foreach ($key in @('HTTP_PROXY','HTTPS_PROXY','ALL_PROXY')) {
        if ($text -cnotmatch ('(?m)^'+$key+'=http://127\.0\.0\.1:17897\r?$')) { throw "请核对 .env 中的 $key" }
    }
    Write-Host '[1/4] Codex 代理地址正确。'
    $run = Read-KitText $runtime
    $match = [regex]::Match($run,'(?m)^[ \t]*-[ \t]+IN-NAME,codex-local,([^,\r\n]+)')
    if (-not $match.Success -or $match.Groups[1].Value.Trim() -eq 'REJECT') { throw '未找到生效的分流组。请重启 Clash，检查订阅和策略组名称。' }
    Write-Host ('[2/4] 生成的规则指向 '+$match.Groups[1].Value.Trim()+'。实时模式请在 Clash 查看。')
    $list = @(Get-NetTCPConnection -LocalAddress '127.0.0.1' -LocalPort $port -State Listen -ErrorAction SilentlyContinue)
    if (-not $list.Count) { throw '本机 17897 未监听。请确认 Clash 已启动，配置已加载。' }
    $owner = (Get-Process -Id $list[0].OwningProcess).ProcessName
    if ($owner -notmatch 'mihomo|clash') { throw "端口由 $owner 占用，已停止测试。" }
    Write-Host "[3/4] 127.0.0.1:17897 正在监听，进程为 $owner。"
    $curl = Join-Path $env:SystemRoot 'System32\curl.exe'
    if (-not (Test-Path -LiteralPath $curl)) { throw '系统没有 curl.exe，请按说明手动验证。' }
    $status = & $curl -q -sS --max-time 12 --noproxy 'invalid.invalid' --proxy 'http://127.0.0.1:17897' -o NUL -w '%{http_code}' 'https://chatgpt.com/'
    if ($LASTEXITCODE -ne 0 -or $status -notmatch '^[1-5]\d\d$') { throw 'HTTPS 测试失败。检查当前模式下的节点和 Clash 连接日志。' }
    Write-Host "[4/4] 收到 HTTPS 响应，HTTP $status。此测试没有使用账号。"
    if ([int]$status -ge 400) { Write-Warning '服务返回错误状态。可以建立加密连接，但无法确认服务可用。' }
    Write-Host '请在 Codex 新开对话验证，查看 Clash 的连接详情和实际节点。'
}
function Install-CodexProxy {
    if ([IO.File]::Exists($active)) { throw '已有安装记录。请先执行检查，换策略组请先还原。' }
    if (-not [IO.Directory]::Exists($codexRoot)) { throw '请先启动一次 Codex，再完全退出。' }
    if (-not [IO.File]::Exists($js) -or -not [IO.File]::Exists($runtime)) { throw '未找到标准版 Clash Verge Rev 配置，详见使用说明。' }
    $old = Read-KitText $js
    $clean = [regex]::Replace($old,'(?m)^[ \t]*//[^\r\n]*','').Trim()
    if ($clean -and $clean -cnotmatch '^function\s+main\s*\(\s*config\s*(,\s*profileName\s*)?\)\s*\{\s*return\s+config\s*;?\s*\}$') {
        throw '已有自定义全局脚本，已保留。请按使用说明手动合并。'
    }
    $run = Read-KitText $runtime
    if ($run -match '(?m)\bcodex-local\b|:\s*[''"]?17897\b' -or [Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners().Port -contains $port) {
        throw '检测到已有同名入口或端口 17897 已用。请勿重复安装。'
    }
    $groups = @(Get-KitGroups $run)
    if (-not $groups.Count) { throw '未找到策略组，请先加载订阅，或按说明手动安装。' }
    $previous = ''
    if ([IO.File]::Exists($envFile)) {
        $previous = Read-KitText $envFile
        if ($previous -match '(?m)^\s*(?:export\s+)?(?:HTTP_PROXY|HTTPS_PROXY|ALL_PROXY|NO_PROXY)\s*=') {
            throw '.env 已有代理设置，为防止覆盖，请按说明手动合并。'
        }
    }
    Write-Host '请选择规则模式跟随的策略组。请选包含可用代理节点的组，不要选直连。'
    for ($i=0;$i -lt $groups.Count;$i++) { Write-Host ("{0,3}. {1}" -f ($i+1),$groups[$i]) }
    $choice = Read-Host '输入组编号并回车；直接回车选择 Proxies'
    if (-not $choice -and $groups -ccontains 'Proxies') { $group = 'Proxies' }
    elseif ($choice -match '^\d{1,4}$' -and [int]$choice -ge 1 -and [int]$choice -le $groups.Count) { $group = $groups[([int]$choice - 1)] }
    else { throw '没有选到有效的策略组。未写入配置。' }
    $scriptText = (Read-KitText (Join-Path $PSScriptRoot 'Script.js')).Replace('"Proxies"',(ConvertTo-Json -InputObject $group -Compress))
    $template = (Read-KitText (Join-Path $PSScriptRoot 'codex.env')).Trim()
    $combined = $previous
    if ($combined.Length -gt 0 -and -not $combined.EndsWith([string][char]10)) { $combined += $crlf }
    $combined += $template + $crlf
    Write-Host "规则模式跟随 $group，全局模式跟随 GLOBAL。将备份后写入以下文件："
    Write-Host $js
    Write-Host $envFile
    Confirm-KitAction '确认安装？'
    $id = Get-Date -Format 'yyyyMMdd-HHmmss-fff'
    $folder = Join-Path $store $id
    [IO.Directory]::CreateDirectory($folder) | Out-Null
    $backupJS = Join-Path $folder 'Script.js'
    $backupEnv = Join-Path $folder 'codex.env'
    [IO.File]::Copy($js,$backupJS)
    $hadEnv = [IO.File]::Exists($envFile)
    if ($hadEnv) { [IO.File]::Copy($envFile,$backupEnv) }
    if ((Read-KitText $backupJS) -cne $old -or ($hadEnv -and (Read-KitText $backupEnv) -cne $previous)) { throw '配置在安装时发生变化，已停止。' }
    $newJs = $utf.GetBytes($scriptText)
    $newEnv = $utf.GetBytes($combined)
    $wroteJs = $false
    $wroteEnv = $false
    try {
        Set-KitBytes $js $newJs
        $wroteJs = $true
        Set-KitBytes $envFile $newEnv
        $wroteEnv = $true
        $record = @{id=$id;hadEnv=$hadEnv;jsHash=(Get-KitHash $js);envHash=(Get-KitHash $envFile);oldJs=(Get-KitHash $backupJS);oldEnv=(Get-KitHash $backupEnv)}
        Set-KitBytes $active ($utf.GetBytes(($record | ConvertTo-Json -Compress)))
    } catch {
        if ($wroteJs) { Set-KitBytes $js ([IO.File]::ReadAllBytes($backupJS)) }
        if ($wroteEnv) {
            if ($hadEnv) { Set-KitBytes $envFile ([IO.File]::ReadAllBytes($backupEnv)) }
            else { [IO.File]::Delete($envFile) }
        }
        throw
    }
    Write-Host "安装完成。备份保存在 $folder，请勿对外分享。"
    Write-Host '先启动 Clash 并检查节点，再运行 02-检查连接，最后打开 Codex。'
}
function Restore-CodexProxy {
    if (-not [IO.File]::Exists($active)) { throw '没有本工具创建的活动备份，未修改文件。' }
    $m = Read-KitText $active | ConvertFrom-Json
    if ($m.id -notmatch '^\d{8}-\d{6}-\d{3}$') { throw '备份标识异常，已停止。' }
    $folder = Join-Path $store $m.id
    $backupJS = Join-Path $folder 'Script.js'
    $backupEnv = Join-Path $folder 'codex.env'
    if ((Get-KitHash $js) -ne $m.jsHash -or (Get-KitHash $envFile) -ne $m.envHash) { throw "安装后配置已变更，已停止以免覆盖。请手动对比备份 $folder" }
    if ((Get-KitHash $backupJS) -ne $m.oldJs -or (Get-KitHash $backupEnv) -ne $m.oldEnv) { throw '备份不完整或已变化，已停止。' }
    Write-Host "将从 $folder 恢复 Script.js 和 Codex 的 .env。"
    if (-not $m.hadEnv) { Write-Host '安装前没有 .env，将移除本工具创建的 .env。' }
    Confirm-KitAction '确认还原？'
    $currentJs = [IO.File]::ReadAllBytes($js)
    $currentEnv = [IO.File]::ReadAllBytes($envFile)
    try {
        Set-KitBytes $js ([IO.File]::ReadAllBytes($backupJS))
        if ($m.hadEnv) { Set-KitBytes $envFile ([IO.File]::ReadAllBytes($backupEnv)) }
        else { [IO.File]::Delete($envFile) }
        [IO.File]::Move($active,(Join-Path $folder 'restored.json'))
    } catch {
        Set-KitBytes $js $currentJs
        Set-KitBytes $envFile $currentEnv
        throw
    }
    Write-Host '已恢复原文件。请依次重启 Clash 和 Codex。'
}
try {
    if (Test-Path -LiteralPath (Join-Path $store 'auto-v2.json') -PathType Leaf) {
        if ($Action -eq 'Install') { throw '已经使用自动部署，不能重复手动安装。' }
        if ($Action -eq 'Restore') {
            Confirm-KitAction '将恢复自动部署前的配置并重新加载 Clash。请确保 Clash 正在运行。'
        }
        & (Join-Path (Split-Path -Parent $PSScriptRoot) 'Auto.ps1') $Action.ToLowerInvariant()
        exit $LASTEXITCODE
    }
    if ($Action -eq 'Check') { Test-KitConnection; exit 0 }
    if (Get-Process -Name 'clash-verge','codex','ChatGPT' -ErrorAction SilentlyContinue) { throw '请保存工作，完全退出 Codex 和 Clash Verge（包括托盘），再运行此工具。' }
    if ($Action -eq 'Install') { Install-CodexProxy } else { Restore-CodexProxy }
} catch { Write-Host ('停止：'+$_.Exception.Message) -ForegroundColor Yellow; exit 1 }

<#
.SYNOPSIS
  deep-research-ultra 引擎依赖一键体检 / 安装（Windows PowerShell 7+）。

.DESCRIPTION
  把散落的引擎依赖一次看全：已装的 skill（只报位置、不重复装）、缺的 CLI、缺的 API key、
  缺 / 坏掉的 MCP server。默认只体检不改文件；确认要装再加 -Apply。

  做的事情：
    1. 体检基础命令（python / npx / uvx / gh / docker）与 API key（只报有无，不打印值）
    2. 在多个宿主 skill 目录找 6 个外部 skill（全部可选、不随本包预装；缺失时打印各自下载安装方式）
    3. 检查 MCP（scripts/.mcp.json）：tavily / firecrawl / bing-hasdata 是否已注册，paper-search 包名是否 404
    4. 检查 defuddle CLI 是否已装
    5. -Apply：按已就绪的 key 注册 tavily / firecrawl / bing-hasdata MCP、修 paper-search 包名、
       安装 defuddle CLI（npm install -g defuddle）；外部 skill 不自动装，仅给出安装方式
    6. -Probe：装完顺手跑 research.py --probe

  免费额度（2026-12-31 核对）：
    Tavily   Researcher 免费 1,000 credits/月，非绑卡（no credit card required）
    Firecrawl Free 1,000 credits/月，无需绑卡（no card）
    Bing MCP（HasData）Free 1,000 credits/月 ≈ 100 次（10 credits/次），无需绑卡（no card）

.EXAMPLE
  pwsh -File .\setup-engines.ps1
  pwsh -File .\setup-engines.ps1 -Apply
  pwsh -File .\setup-engines.ps1 -Apply -Probe
  pwsh -File .\setup-engines.ps1 -Python python -Apply
#>
[CmdletBinding()]
param(
    [string]$Python = '',
    [switch]$Apply,
    [switch]$Probe,
    [switch]$NetCheck
)

$ErrorActionPreference = 'Stop'
$ScriptsDir = $PSScriptRoot
$ProjectDir = Split-Path $ScriptsDir -Parent
$mcpPath = Join-Path $ScriptsDir '.mcp.json'
$writer = Join-Path $ScriptsDir 'mcp_config_writer.py'

function Resolve-PythonExe {
    param([string]$Hint)
    if ($Hint) {
        if (Test-Path $Hint) { return (Resolve-Path -LiteralPath $Hint).Path }
        $hc = Get-Command $Hint -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($hc) {
            $hp = if ($hc.CommandType -eq 'Alias') { $hc.Definition } elseif ($hc.Path) { $hc.Path } else { $hc.Source }
            if ($hp -and (Test-Path $hp)) { return $hp }
        }
        throw "指定的 Python 不存在：$Hint（可从 https://www.python.org/downloads/ 安装，或省略 -Python 自动查找）"
    }
    foreach ($cand in @($env:DRUX_PYTHON, $env:CONDA_PYTHON_EXE)) {
        if ($cand -and (Test-Path $cand)) { return $cand }
    }
    foreach ($n in @('python', 'python3')) {
        $c = Get-Command $n -ErrorAction SilentlyContinue | Select-Object -First 1
        if (-not $c) { continue }
        $p = if ($c.CommandType -eq 'Alias') { $c.Definition } elseif ($c.Path) { $c.Path } else { $c.Source }
        if ($p -and (Test-Path $p)) { return $p }
    }
    throw '找不到 python。安装 Python 3.10+：https://www.python.org/downloads/ （Windows 勾选 Add python.exe to PATH），或用 -Python 指定解释器。'
}

function Have-Key([string]$name) {
    if (-not [string]::IsNullOrWhiteSpace([Environment]::GetEnvironmentVariable($name))) { return $true }
    if (-not [string]::IsNullOrWhiteSpace([Environment]::GetEnvironmentVariable($name, 'User'))) { return $true }
    return -not [string]::IsNullOrWhiteSpace([Environment]::GetEnvironmentVariable($name, 'Machine'))
}

function Import-UserEnv([string]$name) {
    # 把 User 级环境变量搬进当前进程——setx 之后新开的终端才有，当前进程读不到。
    if ([string]::IsNullOrWhiteSpace([Environment]::GetEnvironmentVariable($name))) {
        $u = [Environment]::GetEnvironmentVariable($name, 'User')
        if (-not [string]::IsNullOrWhiteSpace($u)) { Set-Item -Path "Env:$name" -Value $u }
    }
}

function Find-NpmExe {
    # 优先系统自带的 nodejs npm（全局前缀是持久化的 %APPDATA%\npm）；
    # PATH 里豆包沙箱的 npm.ps1 前缀在 sandbox_runtime 里，重装 runtime 就丢。
    $sys = Join-Path $env:ProgramFiles 'nodejs\npm.cmd'
    if (Test-Path $sys) { return $sys }
    $c = Get-Command npm -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($c) { return $c.Source }
    throw '找不到 npm，无法安装 defuddle CLI。先安装 Node.js LTS：https://nodejs.org/'
}

function Find-Skill([string]$name) {
    # 与 engines/skill_engines.py 的 _get_skill_directories() 对齐：项目级与各宿主用户级安装根
    $roots = @(
        (Join-Path (Get-Location).Path '.agents\skills'),
        (Join-Path $env:USERPROFILE '.agents\skills'),
        (Join-Path $env:USERPROFILE '.claude\skills'),
        (Join-Path $env:USERPROFILE '.config\claude\skills'),
        (Join-Path $env:USERPROFILE '.trae-cn\skills'),
        (Join-Path $env:USERPROFILE '.qoder\skills'),
        (Join-Path $env:USERPROFILE '.codex\skills'),
        (Join-Path $env:USERPROFILE 'AppData\Local\Doubao\User Data\Default\.doubao\agent_mode\workspace\.skills'),
        (Join-Path $env:USERPROFILE 'AppData\Local\Doubao\User Data\Default\.doubao\agent_mode\workspace\.user_skills')
    ) | Select-Object -Unique
    foreach ($r in $roots) {
        foreach ($cand in @((Join-Path $r $name), (Join-Path $r "skill_agent_$name"))) {
            foreach ($fn in @('SKILL.md', 'skill.md')) {
                if (Test-Path (Join-Path $cand $fn)) { return $cand }
            }
        }
    }
    return $null
}

function Get-Prop($obj, [string]$name) {
    if ($null -eq $obj) { return $null }
    $prop = $obj.PSObject.Properties[$name]
    if ($prop) { return $prop.Value }
    return $null
}

$py = Resolve-PythonExe -Hint $Python

Write-Host '============================================================' -ForegroundColor Cyan
Write-Host ' deep-research-ultra 引擎依赖体检（默认只看不动；-Apply 才落盘）' -ForegroundColor Cyan
Write-Host '============================================================' -ForegroundColor Cyan
Write-Host "解释器：$py"
Write-Host "脚本目录：$ScriptsDir"
Write-Host "模式：$(if ($Apply) { 'APPLY（会写文件）' } else { 'CHECK（只读）' })"
Write-Host ''

# ---------------------------------------------------------------- 1 基础命令
Write-Host '[1/5] 基础命令' -ForegroundColor Yellow
$cmdChecks = @(
    @{Name = 'python'; Need = $true; Install = 'https://www.python.org/downloads/ （Windows 勾选 Add python.exe to PATH）'},
    @{Name = 'node'; Need = $true; Install = 'https://nodejs.org/ （LTS，自带 npm/npx）'},
    @{Name = 'npx'; Need = $true; Install = 'https://nodejs.org/ （LTS，自带 npm/npx）'},
    @{Name = 'uvx'; Need = $false; Install = 'python -m pip install uv 或 https://docs.astral.sh/uv/getting-started/installation/'},
    @{Name = 'gh'; Need = $false; Install = 'https://cli.github.com/'},
    @{Name = 'docker'; Need = $false; Install = 'https://docs.docker.com/get-docker/'}
)
foreach ($c in $cmdChecks) {
    $found = Get-Command $c.Name -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($found) {
        Write-Host ("  [OK]  {0,-8} {1}" -f $c.Name, $(if ($found.Source) { $found.Source } else { $found.Definition })) -ForegroundColor Green
    }
    elseif ($c.Need) {
        Write-Host ("  [缺]  {0,-8}（必须）安装：{1}" -f $c.Name, $c.Install) -ForegroundColor Red
    }
    else {
        Write-Host ("  [可选]{0,-8} 未装；需要时安装：{1}" -f $c.Name, $c.Install) -ForegroundColor DarkYellow
    }
}

# ---------------------------------------------------------------- 2 API key
Write-Host ''
Write-Host '[2/5] API key（只看有没有设置，不打印值）' -ForegroundColor Yellow
$keySpecs = @(
    @{Name = 'TAVILY_API_KEY'; Req = $false; Why = 'Tavily 搜索（免费 1,000 credits/月，无需绑卡）'; Where = 'https://app.tavily.com'},
    @{Name = 'FIRECRAWL_API_KEY'; Req = $false; Why = 'Firecrawl 搜索+抓取（免费 1,000 credits/月，无需绑卡）'; Where = 'https://www.firecrawl.dev'},
    @{Name = 'TENCENTCLOUD_WSA_APIKEY'; Req = $false; Why = '元宝搜索（腾讯云 WSA，免费额度见活动页）'; Where = 'https://console.cloud.tencent.com/wsapi/index?tab=apikey'},
    @{Name = 'HASDATA_API_KEY'; Req = $false; Why = 'Bing MCP（HasData，免费 1,000 credits/月≈100 次，无需绑卡）'; Where = 'https://app.hasdata.com/sign-up'},
    @{Name = 'EPO_OPS_KEY'; Req = $false; Why = 'EPO OPS 专利检索（免费非付费档 4GB/周，无需绑卡）'; Where = 'https://developers.epo.org'},
    @{Name = 'EPO_OPS_SECRET'; Req = $false; Why = 'EPO OPS 专利检索（建 App 时的 Consumer Secret）'; Where = 'https://developers.epo.org'},
    @{Name = 'SCIVERSE_API_TOKEN'; Req = $false; Why = 'sciverse 学术检索 token'; Where = 'https://sciverse.space'},
    @{Name = 'S2_API_KEY'; Req = $false; Why = 'Semantic Scholar key（消 429 限流）'; Where = 'https://www.semanticscholar.org/product/api'},
    @{Name = 'NCBI_API_KEY'; Req = $false; Why = 'PubMed key（提高请求速率，减少并发掉结果）'; Where = 'https://www.ncbi.nlm.nih.gov/account/settings/'},
    @{Name = 'GITHUB_TOKEN'; Req = $true; Why = 'GitHub 深搜/代码搜索（匿名 60 次/时）'; Where = 'https://github.com/settings/tokens'},
    @{Name = 'GITEE_TOKEN'; Req = $false; Why = 'Gitee 搜索'; Where = 'https://gitee.com/profile/personal_access_tokens'},
    @{Name = 'OPENALEX_MAILTO'; Req = $false; Why = 'OpenAlex polite pool（少 429）'; Where = '填你的邮箱'},
    @{Name = 'CROSSREF_MAILTO'; Req = $false; Why = 'Crossref polite pool（10 请求/秒、并发 3）'; Where = '填你的邮箱'},
    @{Name = 'UNPAYWALL_EMAIL'; Req = $false; Why = 'Unpaywall 开放获取全文'; Where = '填你的邮箱'}
)
$missingKeys = @()
foreach ($k in $keySpecs) { Import-UserEnv $k.Name }
foreach ($k in $keySpecs) {
    $ok = Have-Key $k.Name
    if ($ok) {
        Write-Host ("  [OK]   {0,-18} {1}" -f $k.Name, $k.Why) -ForegroundColor Green
    }
    else {
        if ($k.Req) {
            $missingKeys += $k.Name
            Write-Host ("  [缺]   {0,-18} {1}  -> {2}" -f $k.Name, $k.Why, $k.Where) -ForegroundColor Red
        }
        else {
            Write-Host ("  [可选] {0,-18} {1}  -> {2}" -f $k.Name, $k.Why, $k.Where) -ForegroundColor DarkYellow
        }
    }
}

# ---------------------------------------------------------------- 3 skills
Write-Host ''
Write-Host '[3/5] Skill（全部可选、不随本包预装；扫描 .agents/.claude/.trae-cn/.qoder/.config/claude/.codex/豆包 等安装根）' -ForegroundColor Yellow
$skillSpecs = @(
    @{Name = 'agent-reach'; Desc = '社区通道（B站/YouTube/RSS/Jina 任意网页；登录态通道按红线不开）';
      Install = '上游 https://github.com/Panniantong/Agent-Reach ；安装说明 https://raw.githubusercontent.com/Panniantong/Agent-Reach/main/docs/install.md （需 uv；勿从 PyPI 安装同名包）'},
    @{Name = 'oss-finder'; Desc = '开源项目跨平台搜索（gh CLI 优先）';
      Install = '暂无公开可验证的上游（旧链接 404）；可跳过，内置 GitHub/Gitee/npm/PyPI 源兜底；如有私有版本，把含 SKILL.md 的目录放入任一 skill 安装根'},
    @{Name = 'sciverse'; Desc = '学术论文检索（需要 SCIVERSE_API_TOKEN）';
      Install = '按 https://sciverse.opendatalab.com/docs/sciverse/skills 安装；仓库 https://github.com/opendatalab/Sciverse-Agent-Tools ；或 pip install sciverse 后运行 sciverse auth login'},
    @{Name = 'context7'; Desc = '库文档检索（context7.com API）';
      Install = '运行 npx ctx7 setup（CLI + Skill），或 MCP 包 npx -y @upstash/context7-mcp；仓库 https://github.com/upstash/Context7'},
    @{Name = 'defuddle'; Desc = '网页转 Markdown（需要 npm 的 defuddle CLI）';
      Install = 'CLI：npm install -g defuddle（或 npx defuddle parse <url> --md）；仓库 https://github.com/kepano/defuddle ；skill 可从 https://github.com/obsidianmd/obsidian-skills 获取后放入任一 skill 安装根'},
    @{Name = 'last30days'; Desc = '近 30 天全网调研（可选 key）';
      Install = '仓库 https://github.com/mvanhorn/last30days-skill ；Claude Code：/plugin marketplace add mvanhorn/last30days-skill 后 /plugin install last30days；通用：npx skills add mvanhorn/last30days-skill -g'}
)
$missingSkills = @()
foreach ($s in $skillSpecs) {
    $p = Find-Skill $s.Name
    if ($p) {
        Write-Host ("  [OK]   {0,-12} {1}" -f $s.Name, $p) -ForegroundColor Green
    }
    else {
        $missingSkills += $s.Name
        Write-Host ("  [缺]   {0,-12} {1}" -f $s.Name, $s.Desc) -ForegroundColor Red
        Write-Host ("        安装：{0}" -f $s.Install) -ForegroundColor DarkYellow
    }
}
Write-Host ("  提示：agent-reach 登录态通道（小红书/X/Reddit 等）按既定红线不配置。")
Write-Host ("  提示：Python 依赖未装齐时运行：python -m pip install -r `"$ProjectDir\requirements.txt`"")

# ---------------------------------------------------------------- 4 CLI & MCP
Write-Host ''
Write-Host '[4/5] CLI 与 MCP' -ForegroundColor Yellow

# defuddle CLI
$defuddleCmd = Get-Command defuddle -ErrorAction SilentlyContinue | Select-Object -First 1
$needDefuddleCli = -not $defuddleCmd
if ($defuddleCmd) { Write-Host "  [OK]   defuddle CLI：$($defuddleCmd.Source)" -ForegroundColor Green }
else {
    Write-Host '  [缺]   defuddle CLI → 安装：npm install -g defuddle（需 Node.js https://nodejs.org/）；或临时用 npx defuddle parse <url> --md' -ForegroundColor Red
}

# agent-reach CLI（先查 PATH，再查上游默认独立 venv，不写死用户名/盘符）
$arCmd = Get-Command agent-reach -ErrorAction SilentlyContinue | Select-Object -First 1
$arExe = if ($arCmd) { if ($arCmd.Source) { $arCmd.Source } else { $arCmd.Path } } else { Join-Path $env:USERPROFILE '.agent-reach-venv\Scripts\agent-reach.exe' }
if ($arCmd -or (Test-Path $arExe)) { Write-Host "  [OK]   agent-reach CLI：$arExe" -ForegroundColor Green }
else {
    Write-Host '  [缺]   agent-reach CLI → 安装见上游说明：https://raw.githubusercontent.com/Panniantong/Agent-Reach/main/docs/install.md （需 uv：python -m pip install uv；勿从 PyPI 安装同名包）' -ForegroundColor Red
}

# MCP config
$servers = @()
$mcpLoaded = $false
$mcpObj = $null
if (Test-Path $mcpPath) {
    try {
        $mcpObj = Get-Content $mcpPath -Raw -Encoding UTF8 | ConvertFrom-Json
        $mcpServers = Get-Prop $mcpObj 'mcpServers'
        if ($mcpServers) { $servers = @($mcpServers.PSObject.Properties.Name) }
        $mcpLoaded = $true
    }
    catch { Write-Host "  [错] .mcp.json 解析失败：$($_.Exception.Message)" -ForegroundColor Red }
}
if (-not $mcpLoaded) { Write-Host "  [缺] 找不到或读不了 $mcpPath" -ForegroundColor Red; $servers = @() }
Write-Host ("  scripts/.mcp.json 现有 server：{0}" -f $(if ($servers.Count) { $servers -join ', ' } else { '（空）' }))

$hasTavily = $servers -contains 'tavily'
$hasFirecrawl = $servers -contains 'firecrawl'
$hasBingHasdata = $servers -contains 'bing-hasdata'
$paperArgs = ''
if ($mcpObj -and (Get-Prop (Get-Prop (Get-Prop $mcpObj 'mcpServers') 'paper-search') 'args')) {
    $paperArgs = ((Get-Prop (Get-Prop (Get-Prop $mcpObj 'mcpServers') 'paper-search') 'args') -join ' ')
}
$paperBroken = ($servers -contains 'paper-search') -and ($paperArgs -match 'paper-search-mcp(?!-nodejs)')

$actions = New-Object System.Collections.Generic.List[string]
if (-not $hasTavily) {
    if (Have-Key 'TAVILY_API_KEY') {
        Write-Host '  [待补] tavily MCP 未注册（key 已设 → -Apply 会注册 npx -y tavily-mcp）' -ForegroundColor Yellow
        $actions.Add('tavily')
    }
    else { Write-Host '  [待补] tavily MCP 未注册（先有 TAVILY_API_KEY 再 -Apply）' -ForegroundColor DarkYellow }
}
else { Write-Host '  [OK]   tavily MCP 已注册' -ForegroundColor Green }

if (-not $hasFirecrawl) {
    if (Have-Key 'FIRECRAWL_API_KEY') {
        Write-Host '  [待补] firecrawl MCP 未注册（key 已设 → -Apply 会注册 npx -y firecrawl-mcp）' -ForegroundColor Yellow
        $actions.Add('firecrawl')
    }
    else { Write-Host '  [待补] firecrawl MCP 未注册（先有 FIRECRAWL_API_KEY 再 -Apply）' -ForegroundColor DarkYellow }
}
else { Write-Host '  [OK]   firecrawl MCP 已注册' -ForegroundColor Green }

if (-not $hasBingHasdata) {
    if (Have-Key 'HASDATA_API_KEY') {
        Write-Host '  [待补] bing-hasdata MCP 未注册（key 已设 → -Apply 会注册 npx -y @hasdata/bing-mcp）' -ForegroundColor Yellow
        $actions.Add('bing-hasdata')
    }
    else { Write-Host '  [待补] bing-hasdata MCP 未注册（先有 HASDATA_API_KEY 再 -Apply）' -ForegroundColor DarkYellow }
}
else { Write-Host '  [OK]   bing-hasdata MCP 已注册' -ForegroundColor Green }

if ($paperBroken) {
    Write-Host "  [坏]   paper-search 用的是 paper-search-mcp（npm 404）→ -Apply 改成 paper-search-mcp-nodejs@latest" -ForegroundColor Red
    $actions.Add('paper-search')
}
elseif ($servers -contains 'paper-search') { Write-Host '  [OK]   paper-search 包名正常' -ForegroundColor Green }

if ($needDefuddleCli) { $actions.Add('defuddle') }

if ($NetCheck) {
    Write-Host ''
    Write-Host '  [网测] context7.com 可达性（最多 8 秒）...'
    $code = & curl.exe -s -o NUL -w '%{http_code}' --max-time 8 'https://context7.com/api/v2/libs/search?libraryName=react&query=hooks' 2>$null
    if ($code -and $code -ne '000') { Write-Host "  [OK]   context7.com HTTP $code" -ForegroundColor Green }
    else { Write-Host '  [不通] context7.com 连不上（需代理或换网络）' -ForegroundColor Red }
}

# ---------------------------------------------------------------- 5 动作
Write-Host ''
Write-Host '[5/5] 下一步' -ForegroundColor Yellow
$manual = New-Object System.Collections.Generic.List[string]
if ($missingKeys -contains 'GITHUB_TOKEN') { $manual.Add('设 GITHUB_TOKEN（必需，https://github.com/settings/tokens）') }
if (-not (Have-Key 'TAVILY_API_KEY')) { $manual.Add('注册 Tavily：https://app.tavily.com（免费 1,000 credits/月，无需绑卡），设 TAVILY_API_KEY') }
if (-not (Have-Key 'FIRECRAWL_API_KEY')) { $manual.Add('注册 Firecrawl：https://www.firecrawl.dev（免费 1,000 credits/月，无需绑卡），设 FIRECRAWL_API_KEY') }
if (-not (Have-Key 'HASDATA_API_KEY')) { $manual.Add('注册 HasData Bing MCP：https://app.hasdata.com/sign-up（免费 1,000 credits/月≈100 次 Bing 调用，无需绑卡），设 HASDATA_API_KEY 后重跑 -Apply 注册 bing-hasdata MCP') }
if (-not (Have-Key 'EPO_OPS_KEY')) { $manual.Add('注册 EPO OPS 专利检索：https://developers.epo.org（免费非付费档 4GB/周，无需绑卡；需人工审批），建 App 后设 EPO_OPS_KEY 与 EPO_OPS_SECRET') }
if (-not (Have-Key 'SCIVERSE_API_TOKEN')) { $manual.Add('拿 SCIVERSE_API_TOKEN（https://sciverse.space）——sciverse skill 才可用') }
if ($missingSkills.Count) {
    foreach ($ms in $missingSkills) {
        $spec = $skillSpecs | Where-Object { $_.Name -eq $ms } | Select-Object -First 1
        $manual.Add("缺 skill $ms（可选，不随本包预装）：$($spec.Install)")
    }
}

if ($manual.Count) {
    Write-Host '  需要你手动补：' -ForegroundColor Yellow
    $i = 1
    foreach ($m in $manual) { Write-Host ("    {0}. {1}" -f $i, $m); $i++ }
}
else { Write-Host '  没有需要手动补的 key / skill。' -ForegroundColor Green }

if ($actions.Count -eq 0) {
    Write-Host '  没有可自动落盘的安装项（都齐了，或 key 还没设）。' -ForegroundColor Green
}
else {
    Write-Host ('  脚本可自动做的：' + ($actions -join ', ')) -ForegroundColor Yellow
    if (-not $Apply) {
        Write-Host '  （当前是只读体检。确认后加 -Apply 才会真的装。）' -ForegroundColor DarkYellow
    }
    else {
        foreach ($a in $actions) {
            switch ($a) {
                'tavily' {
                    Write-Host '  -> 注册 tavily MCP ...'
                    & $py $writer --out $mcpPath --server tavily -- npx -y tavily-mcp
                    if ($LASTEXITCODE -ne 0) { throw '注册 tavily 失败' }
                }
                'firecrawl' {
                    Write-Host '  -> 注册 firecrawl MCP ...'
                    & $py $writer --out $mcpPath --server firecrawl -- npx -y firecrawl-mcp
                    if ($LASTEXITCODE -ne 0) { throw '注册 firecrawl 失败' }
                }
                'bing-hasdata' {
                    Write-Host '  -> 注册 bing-hasdata MCP（HasData Bing）...'
                    & $py $writer --out $mcpPath --server bing-hasdata -- npx -y @hasdata/bing-mcp
                    if ($LASTEXITCODE -ne 0) { throw '注册 bing-hasdata 失败' }
                }
                'paper-search' {
                    Write-Host '  -> 修 paper-search 包名 ...'
                    & $py $writer --out $mcpPath --server paper-search -- npx -y paper-search-mcp-nodejs@latest
                    if ($LASTEXITCODE -ne 0) { throw '修 paper-search 失败' }
                }
                'defuddle' {
                    Write-Host '  -> 安装 defuddle CLI（npm install -g defuddle）...'
                    & (Find-NpmExe) install -g defuddle
                    if ($LASTEXITCODE -ne 0) { throw '安装 defuddle 失败' }
                }
            }
        }
        Write-Host '  -Apply 完成（仅自动注册 MCP 与安装 defuddle CLI；外部 skill 按上面的安装方式手动安装）。新环境的 key 需要重开终端才生效。' -ForegroundColor Green
    }
}

if ($Probe) {
    Write-Host ''
    Write-Host '== 运行 research.py --probe ...' -ForegroundColor Yellow
    Push-Location $ScriptsDir
    try { & $py 'research.py' --probe } finally { Pop-Location }
}
param(
    [string]$InstallDir = ""
)

$ErrorActionPreference = 'Stop'
# 保留下载进度条；之前设为 SilentlyContinue 导致所有文件下载看起来像卡住。
$ProgressPreference = 'Continue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
Add-Type -AssemblyName System.IO.Compression.FileSystem -ErrorAction SilentlyContinue

$Branch = 'myself'
$RepoZipMirrors = @(
    [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('aHR0cHM6Ly9naXRlZS5jb20vaWFsbjhpL29tai9yZXBvc2l0b3J5L2FyY2hpdmUvbXlzZWxmLnppcA==')),
    [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('aHR0cHM6Ly9naXRodWIuY29tL2lsYW44aS9vbWovYXJjaGl2ZS9yZWZzL2hlYWRzL215c2VsZi56aXA='))
)
$RepoZip = $RepoZipMirrors[0]
$Repo = $RepoZip.Substring(0, $RepoZip.IndexOf('/repository/')) + '.git'
$PyVersion = '3.10.11'
$Port = 22267
$PypiMirrors = @(
    'https://mirrors.aliyun.com/pypi/simple',
    'https://mirrors.cloud.tencent.com/pypi/simple',
    'https://pypi.tuna.tsinghua.edu.cn/simple',
    'https://pypi.org/simple'
)
$PyMirrors = @(
    # 国内 embeddable Python 镜像优先；NuGet 作为最后兜底
    "https://registry.npmmirror.com/-/binary/python/$PyVersion/python-$PyVersion-embed-amd64.zip",
    "https://mirrors.huaweicloud.com/python/$PyVersion/python-$PyVersion-embed-amd64.zip",
    "https://mirrors.aliyun.com/python-release/windows/python-$PyVersion-embed-amd64.zip",
    "https://www.nuget.org/api/v2/package/python/$PyVersion"
)
$GitMirrors = @(
    'https://registry.npmmirror.com/-/binary/git-for-windows/v2.47.1.windows.1/MinGit-2.47.1-64-bit.zip',
    'https://github.com/git-for-windows/git/releases/download/v2.47.1.windows.1/MinGit-2.47.1-64-bit.zip'
)
$PipMirrors = @(
    'https://mirrors.aliyun.com/pypi/get-pip.py',
    'https://bootstrap.pypa.io/get-pip.py'
)

function Info($message) {
    Write-Host "[OMJ] $message" -ForegroundColor Cyan
}

function Warn($message) {
    Write-Host "[OMJ] $message" -ForegroundColor Yellow
}

# 安装结束（成功或失败）后删除下载缓存，避免残留数百 MB 文件。
function Clear-DownloadCache {
    if ([string]::IsNullOrEmpty($script:downloadDir)) { return }
    if (-not [string]::IsNullOrEmpty($script:origTemp)) { $env:TEMP = $script:origTemp }
    if (-not [string]::IsNullOrEmpty($script:origTmp)) { $env:TMP = $script:origTmp }
    Remove-Item Env:PIP_CACHE_DIR -ErrorAction SilentlyContinue
    # pip 退出后文件句柄可能延迟释放，重试几次再放弃。
    for ($i = 0; $i -lt 5; $i++) {
        if (-not (Test-Path -LiteralPath $script:downloadDir)) { return }
        Remove-Item -LiteralPath $script:downloadDir -Recurse -Force -ErrorAction SilentlyContinue
        if (-not (Test-Path -LiteralPath $script:downloadDir)) { return }
        Start-Sleep -Milliseconds 400
    }
    Warn "缓存目录未能完全删除，可手动删除：$script:downloadDir"
}

function Fail($message) {
    Write-Host "[错误] $message" -ForegroundColor Red
    Clear-DownloadCache
    exit 1
}

function Get-Exe($name) {
    $cmd = Get-Command $name -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    return $null
}

# PowerShell 5.1 在 ErrorActionPreference=Stop 时会把原生命令的 stderr
# 当成终止错误（NativeCommandError）。这里绕过 PowerShell 的原生命令调用，
# 直接用 Process 执行并返回退出码，避免误导性的红色报错。
function Invoke-Exe($file, $arguments, [switch]$Quiet) {
    $argLine = ($arguments | ForEach-Object {
        $a = [string]$_
        if ($a -match '\s') { '"' + ($a -replace '"', '\"') + '"' } else { $a }
    }) -join ' '

    # 非静默命令直接继承控制台，pip 的下载进度条可以实时显示。
    if (-not $Quiet) {
        $proc = Start-Process -FilePath $file -ArgumentList $argLine -NoNewWindow -Wait -PassThru -ErrorAction Stop
        $proc.WaitForExit()
        return $proc.ExitCode
    }

    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $file
    $psi.Arguments = $argLine
    $psi.UseShellExecute = $false
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.CreateNoWindow = $true
    $psi.StandardOutputEncoding = [System.Text.Encoding]::Default
    $psi.StandardErrorEncoding = [System.Text.Encoding]::Default

    $proc = [System.Diagnostics.Process]::Start($psi)
    $outTask = $proc.StandardOutput.ReadToEndAsync()
    $errTask = $proc.StandardError.ReadToEndAsync()
    $proc.WaitForExit()
    $null = $outTask.Result
    $null = $errTask.Result
    return $proc.ExitCode
}

function Test-Zip($path) {
    try {
        $zip = [System.IO.Compression.ZipFile]::OpenRead($path)
        try {
            return ($zip.Entries.Count -gt 0)
        } finally {
            $zip.Dispose()
        }
    } catch {
        return $false
    }
}

function Download-File($urls, $dest, $what, [switch]$Zip, [switch]$NoFail) {
    $curl = Get-Exe 'curl.exe'
    foreach ($url in $urls) {
        Info "正在从 $url 下载$what..."
        $ok = $false

        # 优先用 curl.exe，并显示实时进度条；Gitee 对 Invoke-WebRequest 可能返回拦截页。
        if ($curl) {
            $code = Invoke-Exe $curl @('-L', '--fail', '--retry', '3', '--progress-bar', '-o', $dest, $url)
            if ($code -eq 0 -and (Test-Path $dest) -and ((Get-Item $dest).Length -gt 0)) {
                $ok = $true
            }
        }

        if (-not $ok) {
            # 没有 curl 或 curl 失败时，退回 Invoke-WebRequest，同样显示进度。
            $oldProgress = $ProgressPreference
            try {
                $ProgressPreference = 'Continue'
                Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $dest -TimeoutSec 600
                if ((Test-Path $dest) -and ((Get-Item $dest).Length -gt 0)) {
                    $ok = $true
                }
            } catch {
                $ok = $false
            } finally {
                $ProgressPreference = $oldProgress
            }
        }

        if ($ok -and (-not $Zip -or (Test-Zip $dest))) {
            return $true
        }

        Warn '下载内容无效，尝试下一个下载源...'
        Remove-Item $dest -Force -ErrorAction SilentlyContinue
    }
    if ($NoFail) {
        return $false
    }
    Fail "无法下载$what，请检查网络或代理后重试。"
}

# 安装目录中不保留真实仓库地址。
function Hide-RepoAddress($root) {
    if ([string]::IsNullOrEmpty($Repo)) { return }
    $fake = 'https://localhost/omj.git'
    foreach ($rel in @('deploy/template', 'deploy/config.py', 'config/deploy.yaml')) {
        $file = Join-Path $root $rel
        if (-not (Test-Path $file)) { continue }
        $text = [System.IO.File]::ReadAllText($file)
        if ($text.Contains($Repo)) {
            $text = $text.Replace($Repo, $fake)
            [System.IO.File]::WriteAllText($file, $text, (New-Object System.Text.UTF8Encoding($false)))
        }
    }
}

# MinGit 的 git-remote-https 在 mingw64/bin，git 默认只在 libexec 中查找。
function Copy-GitRemoteHelpers($gitRoot) {
    $gitBin = Join-Path $gitRoot 'mingw64\bin'
    $gitExec = Join-Path $gitRoot 'mingw64\libexec\git-core'
    if (-not (Test-Path $gitBin)) { return }
    New-Item -ItemType Directory -Force -Path $gitExec | Out-Null
    foreach ($helper in @('git-remote-http.exe', 'git-remote-https.exe')) {
        $helperPath = Join-Path $gitBin $helper
        if (Test-Path $helperPath) {
            Copy-Item $helperPath $gitExec -Force
        }
    }
}

# 优先复用系统 Git / 已下载的 MinGit；否则从国内 npmmirror 下载。
function Get-GitForClone {
    $systemGit = Get-Exe 'git'
    if ($systemGit) { return $systemGit }

    $candidates = @(
        (Join-Path $toolkit 'Git\mingw64\bin\git.exe'),
        (Join-Path $downloadDir 'git\mingw64\bin\git.exe')
    )
    foreach ($candidate in $candidates) {
        if (Test-Path $candidate) { return $candidate }
    }

    $tmpGit = Join-Path $env:TEMP 'mingit.zip'
    $gitDir = Join-Path $downloadDir 'git'
    if (-not (Download-File $GitMirrors $tmpGit 'Git 运行时' -Zip -NoFail)) {
        return $null
    }
    try {
        if (Test-Path $gitDir) { Remove-Item $gitDir -Recurse -Force -ErrorAction SilentlyContinue }
        New-Item -ItemType Directory -Force -Path $gitDir | Out-Null
        [System.IO.Compression.ZipFile]::ExtractToDirectory($tmpGit, $gitDir)
        Remove-Item $tmpGit -Force -ErrorAction SilentlyContinue
        Copy-GitRemoteHelpers $gitDir
        $gitExe = Join-Path $gitDir 'mingw64\bin\git.exe'
        if (Test-Path $gitExe) { return $gitExe }
    } catch {
        Warn "Git 运行时解压失败：$($_.Exception.Message)"
    }
    return $null
}

Info '开始安装 OMJ...'

if ($InstallDir) {
    $installDir = [System.IO.Path]::GetFullPath($InstallDir)
} else {
    $installDir = $PSScriptRoot
}
$isDevRepo = ($installDir -eq $PSScriptRoot) -and (Test-Path (Join-Path $PSScriptRoot '.git'))
$downloadDir = Join-Path $installDir '.download'
$toolkit = Join-Path $installDir 'toolkit'
$py = Join-Path $toolkit 'python.exe'
$runtimeMarker = Join-Path $toolkit '.omj_runtime'
$origTemp = $env:TEMP
$origTmp = $env:TMP

$hasRepoFiles = Test-Path (Join-Path $installDir 'server.py')

if (-not $hasRepoFiles -and $installDir -ne $PSScriptRoot) {
    if ((Test-Path $installDir) -and (Get-ChildItem $installDir -Force | Select-Object -First 1)) {
        Fail "安装目录非空：$installDir。请移走其中的文件后重试。"
    }
}

New-Item -ItemType Directory -Force -Path $downloadDir | Out-Null
$env:TEMP = Join-Path $downloadDir 'tmp'
$env:TMP = $env:TEMP
$env:PIP_CACHE_DIR = Join-Path $downloadDir 'pip-cache'
New-Item -ItemType Directory -Force -Path $env:TEMP | Out-Null

# 未预期异常也要清理缓存。
trap {
    Clear-DownloadCache
    Write-Host "[错误] $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}

$repoReady = $false
$gitForClone = Get-GitForClone
$existingGit = Join-Path $installDir '.git'

# 已有 Git 仓库：直接 fetch + reset 到最新，保留 .git。
if ($hasRepoFiles -and $gitForClone -and (Test-Path $existingGit)) {
    Info '正在更新已有 OMJ 仓库到最新...'
    $env:GIT_TERMINAL_PROMPT = '0'
    $code = Invoke-Exe $gitForClone @('-C', $installDir, 'fetch', '--depth', '1', $Repo, $Branch)
    if ($code -eq 0) {
        $code = Invoke-Exe $gitForClone @('-C', $installDir, 'reset', '--hard', 'FETCH_HEAD')
    }
    if ($code -eq 0) {
        $repoReady = $true
    } else {
        Warn 'Git 更新失败，尝试重新克隆覆盖...'
    }
}

# 没有本地 Git 或更新失败：从 Gitee 克隆到临时目录后覆盖代码。
# 这样已有配置/数据不会被删除，只覆盖仓库里存在的文件。
if (-not $repoReady -and $gitForClone) {
    $gitTmp = Join-Path $downloadDir 'omj-git'
    Remove-Item $gitTmp -Recurse -Force -ErrorAction SilentlyContinue
    Info "正在从 Gitee 克隆最新 OMJ（$Branch）..."
    $env:GIT_TERMINAL_PROMPT = '0'
    $code = Invoke-Exe $gitForClone @('clone', '--depth', '1', '--single-branch', '--branch', $Branch, '--progress', $Repo, $gitTmp)
    if ($code -eq 0 -and (Test-Path (Join-Path $gitTmp 'server.py'))) {
        $copyItems = Get-ChildItem -Path $gitTmp -Force
        if (Test-Path $existingGit) {
            # 保留已有 .git，避免覆盖开发仓库历史
            $copyItems = $copyItems | Where-Object { $_.Name -ne '.git' }
        }
        if ($installDir -eq $PSScriptRoot) {
            # 不能覆盖正在运行的 bat/ps1，否则 cmd 会在下载过程中闪退。
            $copyItems = $copyItems | Where-Object { $_.Name -notin @('omj-install.bat', 'omj-install.ps1') }
        }
        $copyItems | Copy-Item -Destination $installDir -Recurse -Force
        Remove-Item $gitTmp -Recurse -Force -ErrorAction SilentlyContinue
        $repoReady = $true
    } else {
        Warn 'Gitee 克隆失败，回退到安装包下载...'
        Remove-Item $gitTmp -Recurse -Force -ErrorAction SilentlyContinue
    }
}

# 最后兜底：安装包 zip。
if (-not $repoReady) {
    $tmpZip = Join-Path $downloadDir 'omj-release.zip'
    $tmpDir = Join-Path $downloadDir ("omj-unzip-" + [Guid]::NewGuid().ToString('N'))
    [void](Download-File $RepoZipMirrors $tmpZip 'OMJ 安装包' -Zip)
    try {
        [System.IO.Compression.ZipFile]::ExtractToDirectory($tmpZip, $tmpDir)
    } catch {
        Fail '安装包解压失败，请检查网络后重试。'
    }
    $source = Get-ChildItem -Path $tmpDir -Directory | Select-Object -First 1
    if (-not $source) {
        Fail '压缩包内容异常，未找到安装目录。'
    }
    New-Item -ItemType Directory -Force -Path $installDir | Out-Null
    $copyItems = Get-ChildItem -Path $source.FullName -Force
    if ($installDir -eq $PSScriptRoot) {
        # 不能覆盖正在运行的 bat/ps1，否则 cmd 会在下载过程中闪退。
        $copyItems = $copyItems | Where-Object { $_.Name -notin @('omj-install.bat', 'omj-install.ps1') }
    }
    $copyItems | Copy-Item -Destination $installDir -Recurse -Force
    Remove-Item $tmpZip, $tmpDir -Recurse -Force -ErrorAction SilentlyContinue
}

if ($hasRepoFiles) {
    Info 'OMJ 代码已更新到最新版本。'
} else {
    Info 'OMJ 代码已安装到最新版本。'
}

# 仅在非开发仓库目录中清理真实仓库地址。
if (-not $isDevRepo) {
    $gitDir = Join-Path $installDir '.git'
    if (Test-Path $gitDir) {
        Remove-Item $gitDir -Recurse -Force -ErrorAction SilentlyContinue
    }
    Hide-RepoAddress $installDir
}

$runtimeOk = (Test-Path $py) -and (Test-Path $runtimeMarker) -and ((Get-Content $runtimeMarker -Raw -ErrorAction SilentlyContinue).Trim() -in @("nuget-$PyVersion", "embed-$PyVersion"))

if (-not $runtimeOk) {
    Info "正在下载 Python $PyVersion 运行环境..."
    $tmpPy = Join-Path $env:TEMP "python-$PyVersion.zip"
    [void](Download-File $PyMirrors $tmpPy 'Python 运行时' -Zip)
    $extractDir = Join-Path $env:TEMP ("python-extract-" + [Guid]::NewGuid().ToString('N'))
    try {
        [System.IO.Compression.ZipFile]::ExtractToDirectory($tmpPy, $extractDir)
    } catch {
        Fail 'Python 运行时解压失败，请检查网络后重试。'
    }
    # NuGet 的 python 包解压后是 tools/；国内镜像的 embeddable 包是根目录。
    $tools = Join-Path $extractDir 'tools'
    if (Test-Path $tools) {
        $pySource = $tools
        $runtimeKind = 'nuget'
    } else {
        $pySource = $extractDir
        $runtimeKind = 'embed'
    }
    if (-not (Test-Path (Join-Path $pySource 'python.exe'))) {
        Fail 'Python 安装包内容异常。'
    }
    if (Test-Path $toolkit) {
        Remove-Item $toolkit -Recurse -Force -ErrorAction SilentlyContinue
    }
    New-Item -ItemType Directory -Force -Path $toolkit | Out-Null
    Get-ChildItem -Path $pySource -Force | Copy-Item -Destination $toolkit -Recurse -Force
    Remove-Item $tmpPy, $extractDir -Recurse -Force -ErrorAction SilentlyContinue

    $pth = Join-Path $toolkit 'python310._pth'
    if ($runtimeKind -eq 'embed') {
        # embeddable 包必须保留 _pth，并加入 site-packages / import site 才能用 pip。
        $pthContent = "python310.zip`r`n.`r`n..`r`nLib\site-packages`r`nimport site`r`n"
        [System.IO.File]::WriteAllText($pth, $pthContent, (New-Object System.Text.UTF8Encoding($false)))
        New-Item -ItemType Directory -Force -Path (Join-Path $toolkit 'Lib\site-packages') | Out-Null
    } elseif (Test-Path $pth) {
        Remove-Item $pth -Force -ErrorAction SilentlyContinue
    }
    [System.IO.File]::WriteAllText($runtimeMarker, "$runtimeKind-$PyVersion", (New-Object System.Text.UTF8Encoding($false)))
}

$gitExe = Join-Path $toolkit 'Git\mingw64\bin\git.exe'
if (-not (Test-Path $gitExe)) {
    $tempGitDir = Join-Path $downloadDir 'git'
    if (Test-Path (Join-Path $tempGitDir 'mingw64\bin\git.exe')) {
        Info '复用已下载的 Git 运行时...'
        $gitDir = Join-Path $toolkit 'Git'
        if (Test-Path $gitDir) {
            Remove-Item $gitDir -Recurse -Force -ErrorAction SilentlyContinue
        }
        New-Item -ItemType Directory -Force -Path $gitDir | Out-Null
        Get-ChildItem -Path $tempGitDir -Force | Copy-Item -Destination $gitDir -Recurse -Force
    } else {
        Info '正在下载 Git 运行时...'
        $tmpGit = Join-Path $env:TEMP 'mingit.zip'
        [void](Download-File $GitMirrors $tmpGit 'Git 运行时' -Zip)
        $gitDir = Join-Path $toolkit 'Git'
        if (Test-Path $gitDir) {
            Remove-Item $gitDir -Recurse -Force -ErrorAction SilentlyContinue
        }
        New-Item -ItemType Directory -Force -Path $gitDir | Out-Null
        try {
            [System.IO.Compression.ZipFile]::ExtractToDirectory($tmpGit, $gitDir)
        } catch {
            Fail 'Git 运行时解压失败，请检查网络后重试。'
        }
        Remove-Item $tmpGit -Force -ErrorAction SilentlyContinue
    }
    Copy-GitRemoteHelpers $gitDir
}

Remove-Item Env:PYTHONHOME -ErrorAction SilentlyContinue
$env:PYTHONPATH = $installDir

$pipCode = Invoke-Exe $py @('-c', 'import pip') -Quiet
if ($pipCode -ne 0) {
    Info '正在安装 pip...'
    $getPip = Join-Path $toolkit 'get-pip.py'
    [void](Download-File $PipMirrors $getPip 'pip 安装脚本')
    $code = Invoke-Exe $py @($getPip, '--no-warn-script-location')
    if ($code -ne 0) {
        Fail 'pip 安装失败。'
    }
    Remove-Item $getPip -Force -ErrorAction SilentlyContinue
}

Info '正在升级 pip...'
foreach ($mirror in $PypiMirrors) {
    $code = Invoke-Exe $py @('-m', 'pip', 'install', '--progress-bar', 'on', '--disable-pip-version-check', '--no-warn-script-location', '--upgrade', 'pip', '-i', $mirror)
    if ($code -eq 0) {
        break
    }
    Warn 'pip 升级失败，尝试下一个源...'
}

Info '正在安装构建工具 wheel...'
$wheelReady = $false
foreach ($mirror in $PypiMirrors) {
    $code = Invoke-Exe $py @('-m', 'pip', 'install', '--progress-bar', 'on', '--disable-pip-version-check', '--no-warn-script-location', '--no-deps', 'wheel==0.37.1', '-i', $mirror)
    if ($code -eq 0) {
        $wheelReady = $true
        break
    }
    Warn 'wheel 安装失败，尝试下一个源...'
}
if (-not $wheelReady) {
    Fail '构建工具 wheel 安装失败，无法安装源码包。'
}

$futureWheel = Join-Path $PSScriptRoot 'vendor\future-0.18.3-py3-none-any.whl'
if (Test-Path $futureWheel) {
    Info '正在预装 future...'
    $code = Invoke-Exe $py @('-m', 'pip', 'install', '--progress-bar', 'on', '--disable-pip-version-check', '--no-warn-script-location', '--no-deps', '--no-index', $futureWheel)
    if ($code -ne 0) {
        Warn 'future 预装失败，将继续尝试在线安装。'
    }
}

$requirements = Join-Path $installDir 'requirements.txt'
Info '正在安装依赖（首次安装需要几分钟）...'
$usedMirror = ''
foreach ($mirror in $PypiMirrors) {
    Info "使用源：$mirror"
    $code = Invoke-Exe $py @('-m', 'pip', 'install', '--progress-bar', 'on', '--disable-pip-version-check', '--no-warn-script-location', '--retries', '5', '--timeout', '60', '--prefer-binary', '-r', $requirements, '-i', $mirror)
    if ($code -eq 0) {
        $usedMirror = $mirror
        break
    }
    Warn '该源安装失败，尝试下一个...'
}
if (-not $usedMirror) {
    Fail '依赖安装失败，请查看上方日志。'
}

Info '正在校准 setuptools（保留 pkg_resources）...'
$code = Invoke-Exe $py @('-m', 'pip', 'install', '--progress-bar', 'on', '--disable-pip-version-check', '--no-warn-script-location', '--retries', '5', '--timeout', '60', 'setuptools==80.9.0', '-i', $usedMirror)
if ($code -ne 0) {
    Fail '安装兼容版 setuptools 失败，adbutils 将无法导入。'
}

Info '正在清理构建工具...'
# wheel 0.37.1 与 requirements 固定的 packaging 20.9 兼容，保留即可。

$adbInToolkit = Join-Path $toolkit 'Lib\site-packages\adbutils\binaries\adb.exe'
$systemAdb = Get-Exe 'adb'
if (Test-Path $adbInToolkit) {
    $adbPath = $adbInToolkit.Replace('\', '/')
    $adbOk = 'true'
} elseif ($systemAdb) {
    $adbPath = $systemAdb.Replace('\', '/')
    $adbOk = 'true'
} else {
    $adbPath = 'adb'
    $adbOk = 'false'
    Warn '未找到 ADB，将跳过设备连接和 uiautomator2 初始化。'
}

$pythonPath = $py.Replace('\', '/')

# 开发仓库中保留本地改动：否则 OmjHelper 的自动更新会 reset --hard，
# 把安装器自身未提交的修改一并丢弃。
$keepLocalChanges = if ($isDevRepo) { 'true' } else { 'false' }

$deployYaml = @"
Deploy:
  Git:
    Repository: $Repo
    Branch: $Branch
    GitExecutable: ./toolkit/Git/mingw64/bin/git.exe
    AutoUpdate: true
    KeepLocalChanges: $keepLocalChanges
  Python:
    PythonExecutable: $pythonPath
    PypiMirror: $usedMirror
    InstallDependencies: false
  Adb:
    AdbExecutable: $adbPath
    ReplaceAdb: $adbOk
    AutoConnect: $adbOk
    InstallUiautomator2: false
  Webui:
    Language: zh-CN
    WebuiPort: $Port
"@

$configDir = Join-Path $installDir 'config'
New-Item -ItemType Directory -Force -Path $configDir | Out-Null
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText((Join-Path $configDir 'deploy.yaml'), $deployYaml, $utf8NoBom)

# 一键下载/更新到此为止：只拉取代码、准备运行环境。
# 不启动 OMJ 服务，不杀现有 OMJ/Python 进程，也不替换/启动 ADB。
Info '代码与运行环境已准备完成（未启动服务、未修改 ADB/现有进程）。'

$startBat = @"
@echo off
cd /d "%~dp0"
set "PYTHONPATH=%~dp0"
set "PATH=%~dp0toolkit\Git\mingw64\bin;%PATH%"
set "PADDLE_PDX_CACHE_HOME=%~dp0models"
set "HF_HOME=%~dp0models\huggingface"
set "MODELSCOPE_CACHE=%~dp0models\modelscope"
"toolkit\python.exe" server.py
pause
"@
[System.IO.File]::WriteAllText((Join-Path $installDir 'start-omj.bat'), $startBat, $utf8NoBom)

Clear-DownloadCache

# 一键下载/更新到此为止：只准备仓库与运行环境，不启动 OMJ 服务。
# 服务启动统一交给 OmjHelper（OASX）的部署流程。
Info '下载/更新完成。'
Info "安装目录：$installDir"
Info '未启动服务、未修改 ADB/现有进程。请启动 OmjHelper 完成部署并启动服务。'

[CmdletBinding()]
param(
    [Parameter()]
    [string]$ProjectPath,

    [Parameter()]
    [ValidateRange(10, 1800)]
    [int]$TimeoutSeconds = 300,

    [Parameter()]
    [ValidateRange(1, 30)]
    [int]$PollIntervalSeconds = 3,

    [Parameter()]
    [switch]$NoLaunch
)

$ErrorActionPreference = 'Stop'

function Get-NormalizedPath {
    param([Parameter(Mandatory)][string]$Path)

    return [System.IO.Path]::GetFullPath($Path).TrimEnd(
        [System.IO.Path]::DirectorySeparatorChar,
        [System.IO.Path]::AltDirectorySeparatorChar)
}

function ConvertFrom-UnityJson {
    param(
        [Parameter(Mandatory)][object[]]$Output,
        [Parameter(Mandatory)][string]$Operation
    )

    $text = ($Output | ForEach-Object { $_.ToString() }) -join [Environment]::NewLine
    try {
        return $text | ConvertFrom-Json
    }
    catch {
        $start = $text.IndexOf('{')
        $end = $text.LastIndexOf('}')
        if ($start -ge 0 -and $end -gt $start) {
            return $text.Substring($start, $end - $start + 1) | ConvertFrom-Json
        }

        throw "$Operation did not return JSON. Output: $text"
    }
}

function Invoke-UnityJson {
    param(
        [Parameter(Mandatory)][string[]]$Arguments,
        [Parameter(Mandatory)][string]$Operation,
        [switch]$AllowFailure
    )

    $previousErrorActionPreference = $ErrorActionPreference
    try {
        # Windows PowerShell promotes redirected native stderr to a terminating
        # error under Stop. Read the actual exit code so optional probes can fall back.
        $ErrorActionPreference = 'Continue'
        $output = @(& $script:UnityCli.Source @Arguments 2>&1)
        $exitCode = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $previousErrorActionPreference
    }
    if ($exitCode -ne 0) {
        if ($AllowFailure) { return $null }
        $text = ($output | ForEach-Object { $_.ToString() }) -join [Environment]::NewLine
        throw "$Operation failed with exit code $exitCode. Output: $text"
    }

    try {
        $json = ConvertFrom-UnityJson -Output $output -Operation $Operation
    }
    catch {
        if ($AllowFailure) {
            return $null
        }
        throw
    }

    if (-not $AllowFailure -and $json.PSObject.Properties.Name -contains 'success' -and -not $json.success) {
        $details = @($json.errors) -join '; '
        throw "$Operation reported failure. $details"
    }

    return $json
}

function Find-ProjectInstance {
    param(
        [Parameter(Mandatory)][object]$PipelineList,
        [Parameter(Mandatory)][string]$NormalizedProjectPath
    )

    return @($PipelineList.data.instances) |
        Where-Object {
            $_.projectPath -and
            (-not $_.role -or $_.role -eq 'main') -and
            (Get-NormalizedPath $_.projectPath).Equals(
                $NormalizedProjectPath,
                [System.StringComparison]::OrdinalIgnoreCase)
        } |
        Select-Object -First 1
}

function Get-UnityPipelineList {
    param([switch]$AllowFailure)

    $arguments = @('pipeline', $script:PipelineListCommand, '--format', 'json', '--non-interactive')
    Invoke-UnityJson -Arguments $arguments -Operation "unity pipeline $script:PipelineListCommand" -AllowFailure:$AllowFailure
}

function Get-ProjectUnityEditorProcess {
    param([Parameter(Mandatory)][string]$NormalizedProjectPath)

    # Pipeline 1.0 can retain isRunning=true after a native crash. Verify the
    # actual project main process; import workers must never prevent bootstrap.
    return @(Get-CimInstance Win32_Process -Filter "Name='Unity.exe'" -ErrorAction Stop) |
        Where-Object {
            $commandLine = $_.CommandLine
            if (-not $commandLine -or $commandLine -match '(?i)(?:^|\s)-assetImportWorker(?:\s|$)|(?:^|\s)-name\s+"?AssetImportWorker') { return $false }
            $match = [regex]::Match($commandLine, '(?i)(?:^|\s)-projectPath\s+(?:"([^"]+)"|(\S+))')
            if (-not $match.Success) { return $false }
            $projectArgument = if ($match.Groups[1].Success) { $match.Groups[1].Value } else { $match.Groups[2].Value }
            (Get-NormalizedPath $projectArgument).Equals($NormalizedProjectPath, [StringComparison]::OrdinalIgnoreCase)
        } | Select-Object -First 1
}

function Invoke-UnityMcpTool {
    param(
        [Parameter(Mandatory)][string]$ToolName,
        [Parameter(Mandatory)][string]$InputJson
    )

    $mcpCli = Get-Command unity-mcp-cli -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $mcpCli) {
        return $false
    }

    $previousErrorActionPreference = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        $output = @($InputJson | & $mcpCli.Source run-tool $ToolName --input-file - 2>&1)
        $exitCode = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $previousErrorActionPreference
    }

    if ($exitCode -ne 0) {
        Write-Verbose (($output | ForEach-Object { $_.ToString() }) -join [Environment]::NewLine)
        return $false
    }

    return $true
}

if ([string]::IsNullOrWhiteSpace($ProjectPath)) {
    $ProjectPath = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
}

$resolvedProjectPath = Get-NormalizedPath $ProjectPath
$projectVersionPath = Join-Path $resolvedProjectPath 'ProjectSettings\ProjectVersion.txt'
if (-not (Test-Path -LiteralPath $projectVersionPath -PathType Leaf)) {
    throw "Not a Unity project or ProjectVersion.txt is missing: $resolvedProjectPath"
}

$versionLine = Get-Content -LiteralPath $projectVersionPath |
    Where-Object { $_ -match '^m_EditorVersion:\s*(.+)$' } |
    Select-Object -First 1
if (-not $versionLine -or $versionLine -notmatch '^m_EditorVersion:\s*(.+)$') {
    throw "Could not read m_EditorVersion from $projectVersionPath"
}
$expectedUnityVersion = $Matches[1].Trim()

$script:UnityCli = Get-Command unity -All -CommandType Application -ErrorAction SilentlyContinue |
    Sort-Object @{ Expression = {
        try {
            $candidateVersion = (& $_.Source --version 2>$null | Out-String).Trim()
            if ($candidateVersion -match '^\d+\.\d+\.\d+') { [version]$Matches[0] } else { [version]'0.0.0' }
        } catch { [version]'0.0.0' }
    }; Descending = $true } |
    Select-Object -First 1
if (-not $script:UnityCli) {
    throw "Unity CLI ('unity') was not found on PATH. Install the Unity CLI before running Unity tasks."
}

$cliVersionOutput = @(& $script:UnityCli.Source --version 2>&1)
$cliVersionExitCode = $LASTEXITCODE
if ($cliVersionExitCode -ne 0) {
    throw "Unity CLI exists but could not run: $($script:UnityCli.Source)"
}
$cliVersion = ($cliVersionOutput | Select-Object -First 1).ToString().Trim()

$script:PipelineListCommand = 'editors'
$pipelineList = Get-UnityPipelineList -AllowFailure
if (-not $pipelineList -or -not $pipelineList.success) {
    # CLI 1.1 renamed this command, keeping the same editor inventory.
    $script:PipelineListCommand = 'list'
    $pipelineList = Get-UnityPipelineList
}
$instance = Find-ProjectInstance -PipelineList $pipelineList -NormalizedProjectPath $resolvedProjectPath

$editorProcess = Get-ProjectUnityEditorProcess -NormalizedProjectPath $resolvedProjectPath
if (-not $editorProcess) {
    if ($NoLaunch) {
        throw "Unity Editor is not running for $resolvedProjectPath and -NoLaunch was specified."
    }

    Write-Host "Unity Editor is not running. Launching $expectedUnityVersion for $resolvedProjectPath ..."
    $launchArgs = @(
        'open',
        ('"{0}"' -f $resolvedProjectPath),
        '--editor-version',
        $expectedUnityVersion,
        '--format',
        'json',
        '--non-interactive'
    )
    Start-Process -FilePath $script:UnityCli.Source -ArgumentList $launchArgs -WindowStyle Hidden | Out-Null
}

$deadline = [DateTime]::UtcNow.AddSeconds($TimeoutSeconds)
$startedWaitingAt = [DateTime]::UtcNow
$lastPipelineSummary = $null
$lastEditorStatus = $null
$assetRefreshAttempted = $false
$menuStartAttempted = $false
$editorStatusCommand = $null

while ([DateTime]::UtcNow -lt $deadline) {
    $editorProcess = Get-ProjectUnityEditorProcess -NormalizedProjectPath $resolvedProjectPath
    $pipelineList = Get-UnityPipelineList -AllowFailure

    if ($pipelineList) {
        $instance = Find-ProjectInstance -PipelineList $pipelineList -NormalizedProjectPath $resolvedProjectPath
        if ($instance) {
            $lastPipelineSummary = $instance
        }

        $instanceMatchesProcess = $editorProcess -and $instance -and
            (-not $instance.pid -or $instance.pid -eq $editorProcess.ProcessId)
        if ($instanceMatchesProcess -and $instance.isRunning -and $instance.hasPipelinePackage -and $instance.pipelineServer.isReachable) {
            if (-not $editorStatusCommand) {
                # The CLI 1.1 bare listing reports only command group counts.
                $catalogArguments = @('command', '--project-path', $resolvedProjectPath,
                    '--caller', 'plugin', '--skill', 'unity-cli', '--format', 'json')
                $flatCatalogArguments = $catalogArguments + @('pipeline list_commands', '--detail', 'compact')
                $catalog = Invoke-UnityJson -Arguments $flatCatalogArguments -Operation 'Unity command discovery' -AllowFailure
                $commands = if ($catalog.commands) { $catalog.commands }
                    elseif ($catalog.data.result.commands) { $catalog.data.result.commands }
                    else { $catalog.data.commands }
                if (-not $commands) {
                    $catalog = Invoke-UnityJson -Arguments $catalogArguments -Operation 'Unity command discovery' -AllowFailure
                    $commands = $catalog.data.commands
                }
                $commandNames = @($commands | ForEach-Object { if ($_.command) { $_.command } else { $_.name } })
                if ($commandNames -contains 'editor status') { $editorStatusCommand = 'editor status' }
                elseif ($commandNames -contains 'editor_status') { $editorStatusCommand = 'editor_status' }
            }
            $lastEditorStatus = Invoke-UnityJson -Arguments @(
                'command',
                '--project-path', $resolvedProjectPath,
                # CLI metadata must precede the positional Editor command; older
                # clients otherwise forward these flags as Editor parameters.
                '--caller', 'plugin', '--skill', 'unity-cli',
                '--format', 'json',
                '--non-interactive',
                $(if ($editorStatusCommand) { $editorStatusCommand } else { 'editor_status' })
            ) -Operation 'unity command editor_status' -AllowFailure

            if ($lastEditorStatus -and
                ($lastEditorStatus.success -or
                    ($lastEditorStatus.PSObject.Properties.Name -notcontains 'success' -and
                        $lastEditorStatus.projectPath -and $lastEditorStatus.unityVersion))) {
                $statusData = if ($lastEditorStatus.data.result) {
                    $lastEditorStatus.data.result
                }
                elseif ($lastEditorStatus.data) {
                    $lastEditorStatus.data
                }
                elseif ($lastEditorStatus.result) { $lastEditorStatus.result }
                else { $lastEditorStatus }
                $reportedPath = if ($statusData.projectPath) { Get-NormalizedPath $statusData.projectPath } else { $null }
                $pathMatches = $reportedPath -and $reportedPath.Equals(
                    $resolvedProjectPath,
                    [System.StringComparison]::OrdinalIgnoreCase)
                $versionMatches = $statusData.unityVersion -eq $expectedUnityVersion
                $ready = $statusData.status -eq 'ready' -and
                    (-not $statusData.role -or $statusData.role -eq 'main') -and
                    -not $statusData.compiling -and
                    -not $statusData.domainReloadInProgress

                if ($pathMatches -and $versionMatches -and $ready) {
                    [pscustomobject]@{
                        success = $true
                        projectPath = $resolvedProjectPath
                        expectedUnityVersion = $expectedUnityVersion
                        actualUnityVersion = $statusData.unityVersion
                        unityCliVersion = $cliVersion
                        editorPid = $editorProcess.ProcessId
                        pipelineVersion = $instance.pipelineVersion
                        pipelineReachable = $true
                        editorStatus = $statusData.status
                    } | ConvertTo-Json -Depth 5
                    exit 0
                }
            }
        }

        if ($instanceMatchesProcess -and $instance.isRunning -and $instance.hasPipelinePackage -and -not $instance.pipelineServer.isReachable) {
            $waitedSeconds = ([DateTime]::UtcNow - $startedWaitingAt).TotalSeconds

            if (-not $assetRefreshAttempted -and $waitedSeconds -ge 10) {
                $assetRefreshAttempted = $true
                Write-Host 'Pipeline Server is not reachable. Refreshing the Unity AssetDatabase through Unity MCP ...'
                [void](Invoke-UnityMcpTool -ToolName 'assets-refresh' -InputJson '{}')
            }
            elseif (-not $menuStartAttempted -and $waitedSeconds -ge 25) {
                $menuStartAttempted = $true
                Write-Host 'Pipeline Server is still not reachable. Requesting Window/Pipeline/Start Server through Unity MCP ...'
                $startServerInput = @{
                    filter = @{
                        namespace = 'UnityEditor'
                        typeName = 'EditorApplication'
                        methodName = 'ExecuteMenuItem'
                        inputParameters = @(
                            @{ typeName = 'System.String'; name = 'menuItemPath' }
                        )
                    }
                    knownNamespace = $true
                    typeNameMatchLevel = 6
                    methodNameMatchLevel = 6
                    parametersMatchLevel = 2
                    inputParameters = @(
                        @{
                            typeName = 'System.String'
                            name = 'menuItemPath'
                            value = 'Window/Pipeline/Start Server'
                        }
                    )
                    executeInMainThread = $true
                } | ConvertTo-Json -Depth 8 -Compress
                [void](Invoke-UnityMcpTool -ToolName 'reflection-method-call' -InputJson $startServerInput)
            }
        }
    }

    Start-Sleep -Seconds $PollIntervalSeconds
}

$descriptorPath = Join-Path $resolvedProjectPath 'Library\Pipeline\.unity-pipeline-port'
$diagnostic = [pscustomobject]@{
    success = $false
    projectPath = $resolvedProjectPath
    expectedUnityVersion = $expectedUnityVersion
    unityCli = $script:UnityCli.Source
    unityCliVersion = $cliVersion
    descriptorExists = Test-Path -LiteralPath $descriptorPath
    lastPipelineInstance = $lastPipelineSummary
    lastEditorStatus = $lastEditorStatus
    assetRefreshAttempted = $assetRefreshAttempted
    menuStartAttempted = $menuStartAttempted
    hint = 'Check Unity compilation errors, Safe Mode, modal dialogs, and the Pipeline package/server state.'
}
throw "Unity Pipeline preflight timed out after $TimeoutSeconds seconds.`n$($diagnostic | ConvertTo-Json -Depth 8)"

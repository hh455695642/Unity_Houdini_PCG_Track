param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('CityRoad', 'Track', 'Terrain', 'StreetBuilding', 'Rendering')]
    [string]$Module,

    [Parameter(Mandatory = $true)]
    [ValidateSet('Capture', 'VerifyFast', 'VerifyFull')]
    [string]$Stage,

    [Parameter(Mandatory = $true)]
    [string]$ChangeManifest,

    [string]$HythonPath = 'D:\Software\Side Effects Software\Houdini 21.0.440\bin\hython.exe',
    [string]$HoudiniHost = '127.0.0.1',
    [int]$HoudiniPort = 18811
)

$ErrorActionPreference = 'Stop'
if ($Module -eq 'Rendering') {
    & python (Join-Path $PSScriptRoot 'rendering_regression.py') --stage $Stage --manifest $ChangeManifest
    if ($LASTEXITCODE -ne 0) { throw "Rendering $Stage failed." }
    return
}
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$projectRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..'))
$manifestPath = [System.IO.Path]::GetFullPath((Join-Path $projectRoot $ChangeManifest))
$gateScript = Join-Path $projectRoot 'HoudiniProject\PCG_Track_21.0.440\scripts\tools\pcg_regression_gate.py'
$cityRoadValidator = Join-Path $projectRoot 'HoudiniProject\PCG_Track_21.0.440\scripts\tools\validate_cityroad_contract.py'
$trackValidator = Join-Path $projectRoot 'HoudiniProject\PCG_Track_21.0.440\scripts\tools\verify_curve_road_test.py'
$terrainValidator = Join-Path $projectRoot 'HoudiniProject\PCG_Track_21.0.440\scripts\tools\validate_terrain_shape_params.py'
$streetBuildingValidator = Join-Path $projectRoot 'HoudiniProject\PCG_Track_21.0.440\scripts\tools\validate_streetbuilding_contract.py'

$moduleConfig = @{
    CityRoad = @{
        Hda = 'Assets/PCG/HDA/City/CityRoad.hda'
        Hip = 'HoudiniProject/PCG_Track_21.0.440/PCG_Bike_CityRoad.hip'
        Scene = 'Assets/PCG/Scenes/PCG_City.unity'
        Search = 'CityRoad'
    }
    Track = @{
        Hda = 'Assets/PCG/HDA/Track.hda'
        Hip = 'HoudiniProject/PCG_Track_21.0.440/PCG_Bike_Track.hip'
        Scene = 'Assets/PCG/Scenes/PCG.unity'
        Search = 'Track'
    }
    Terrain = @{
        Hda = 'Assets/PCG/HDA/Terrain.hda'
        Hip = 'HoudiniProject/PCG_Track_21.0.440/PCG_Bike_Terrain.hip'
        Scene = 'Assets/PCG/Scenes/PCG.unity'
        Search = 'Terrain'
    }
    StreetBuilding = @{
        Hda = 'Assets/PCG/HDA/City/StreetBuilding.hda'
        Hip = 'HoudiniProject/PCG_Track_21.0.440/PCG_Bike_StreetBuilding.hip'
        Search = 'StreetBuilding'
    }
}

function Write-Step {
    param([string]$Status, [string]$Message)
    Write-Host ('[{0}] {1}' -f $Status, $Message)
}

function Invoke-Hython {
    param([string[]]$Arguments)
    $previousErrorActionPreference = $ErrorActionPreference
    try {
        # Windows PowerShell promotes native stderr lines to ErrorRecord when
        # ErrorActionPreference is Stop. Capture the real process exit code.
        $ErrorActionPreference = 'Continue'
        $output = & $HythonPath @Arguments 2>&1
        $exitCode = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $previousErrorActionPreference
    }
    if ($output) {
        $output | ForEach-Object { Write-Host ([string]$_) }
    }
    if ($exitCode -ne 0) {
        throw "hython command failed with exit code $exitCode"
    }
}

function Convert-PcgUnityReply {
    param([string]$Text, [int]$ExitCode, [string]$Kind)
    $failure = { param([string]$Message) [pscustomobject]@{ success=$false; errors=@($Message); data=$null } }
    if ($ExitCode -ne 0) { return (& $failure "Unity $Kind failed (exit $ExitCode): $Text") }
    if ([string]::IsNullOrWhiteSpace($Text)) {
        # An async launch may have no result on CLI 1.1. The subsequent status
        # and exact, fresh test XML still determine whether the run passed.
        if ($Kind -eq 'test_run') { return [pscustomobject]@{ success=$true; data=$null } }
        return (& $failure "Unity $Kind returned no response.")
    }
    try { $payload = ConvertFrom-Json -InputObject $Text -ErrorAction Stop }
    catch {
        # CLI 1.1 emits list results as one JSON record per line.
        if ($Kind -notin @('scenes','assets','tests')) {
            return (& $failure "Unity $Kind returned invalid JSON.")
        }
        try {
            $payload = @($Text -split '\r?\n' | Where-Object { $_.Trim() } |
                ForEach-Object { ConvertFrom-Json -InputObject $_ -ErrorAction Stop })
        }
        catch { return (& $failure "Unity $Kind returned invalid JSON records.") }
    }

    if ($payload -is [pscustomobject] -and $payload.PSObject.Properties['success']) {
        if ($payload.success -isnot [bool] -or $payload.data.success -eq $false) {
            return (& $failure "Unity $Kind reported command failure: $Text")
        }
        return $payload
    }

    $valid = $false
    switch ($Kind) {
        'catalog' {
            if ($payload.commands) { return [pscustomobject]@{ success=$true; data=$payload } }
        }
        'eval' { $valid = $payload -is [bool] -and $payload }
        'editor' {
            $valid = $payload.playMode -is [string] -and $payload.compiling -is [bool] -and
                $payload.domainReloadInProgress -is [bool] -and $payload.projectPath -is [string] -and
                $payload.role -eq 'main' -and [System.IO.Path]::GetFullPath($payload.projectPath).TrimEnd('\','/') -eq
                [System.IO.Path]::GetFullPath($projectRoot).TrimEnd('\','/')
        }
        'console' { $valid = $null -ne $payload -and $payload.dropped -is [bool] -and $payload.PSObject.Properties['entries'] }
        'refresh' { $valid = $payload.status -in @('compiling','completed','idle','ready','up_to_date') }
        'save_scene' {
            $valid = $payload.type -eq 'SceneAsset' -and $payload.assetPath -is [string] -and
                -not [string]::IsNullOrWhiteSpace($payload.assetPath)
        }
        'test_run' { $valid = $payload.status -in @('running','completed') }
        'test_status' { $valid = $payload.status -in @('running','no_tests','completed','failed','cancelled') }
        'test_cancel' { $valid = $payload.status -in @('cancelled','no_tests') }
        default {
            if ($Kind -in @('scenes','assets','tests')) {
                $container = @{scenes='scenes'; assets='assets'; tests='Tests'}[$Kind]
                $wrappedRecords = $null -ne $payload -and $payload.PSObject.Properties[$container]
                $records = if ($wrappedRecords) { @($payload.$container) } elseif ($null -ne $payload) { @($payload) }
                $valid = $null -ne $records -or $Text.Trim() -eq '[]' -or $wrappedRecords
                foreach ($record in $records) {
                    $recordValid = switch ($Kind) {
                        'scenes' { $record.path -is [string] -and $record.isDirty -is [bool] }
                        'assets' { -not [string]::IsNullOrWhiteSpace($record.assetPath) }
                        'tests' {
                            -not [string]::IsNullOrWhiteSpace($record.FullName) -and
                                -not [string]::IsNullOrWhiteSpace($record.Assembly)
                        }
                    }
                    if (-not $recordValid) { $valid = $false; break }
                }
                if ($Kind -eq 'assets' -and @($records).Count -ge 20 -and
                    -not $payload.PSObject.Properties['truncated']) { $valid = $false }
                if ($valid -and -not $wrappedRecords) { $payload = @($records) }
            }
        }
    }
    if (-not $valid) { return (& $failure "Unity $Kind returned an unexpected result: $Text") }
    return [pscustomobject]@{ success=$true; data=[pscustomobject]@{ result=$payload } }
}

function Resolve-PcgUnityCommand {
    param([string]$LegacyName)
    if (-not $script:PcgCommandNames) {
        $catalogText = (& unity command --caller plugin --skill unity-cli --project-path $projectRoot --json | Out-String)
        $catalog = Convert-PcgUnityReply $catalogText $LASTEXITCODE 'catalog'
        if (-not $catalog.success -or -not $catalog.data.commands) {
            # CLI 1.1 lists command families by default.
            $catalogText = (& unity command --caller plugin --skill unity-cli --project-path $projectRoot 'pipeline list_commands' --detail compact --json | Out-String)
            $catalog = Convert-PcgUnityReply $catalogText $LASTEXITCODE 'catalog'
        }
        if (-not $catalog.success -or -not $catalog.data.commands) { throw 'Unity typed command discovery failed.' }
        $script:PcgCommandNames = @($catalog.data.commands | ForEach-Object { if ($_.command) { $_.command } else { $_.name } })
    }
    if ($script:PcgCommandNames -contains $LegacyName) { return $LegacyName }
    $grouped = @{
        editor_status='editor status'; list_open_scenes='scene list_open'; find_assets='asset find'; console='console get'
        save_scene='scene save'; list_tests='test list'; run_tests='test run'; test_status='test status'; cancel_tests='test cancel'
        eval='script eval'; recompile='script recompile'
    }[$LegacyName]
    if ($grouped -and $script:PcgCommandNames -contains $grouped) { return $grouped }
    throw "Required typed Pipeline command is unavailable: $LegacyName"
}

function Invoke-UnityTool {
    param([string]$Tool, [hashtable]$InputObject)
    if ($Tool -eq 'assets-refresh') {
        # Pipeline's typed recompile command calls AssetDatabase.Refresh even when
        # no scripts changed. The old MCP server is not part of this project link.
        $rawReply = (& unity command --caller plugin --skill unity-cli --project-path $projectRoot (Resolve-PcgUnityCommand 'recompile') --json | Out-String)
        $reply = Convert-PcgUnityReply $rawReply $LASTEXITCODE 'refresh'
        if (-not $reply.success) {
            throw 'Pipeline AssetDatabase refresh failed.'
        }
        return @{ structured = @{ result = $reply.data.result } }
    }
    if ($Tool -in @('editor-application-get-state', 'scene-list-opened', 'assets-find', 'console-get-logs')) {
        $cliName = switch ($Tool) {
            'editor-application-get-state' { 'editor_status' }
            'scene-list-opened' { 'list_open_scenes' }
            'assets-find' { 'find_assets' }
            'console-get-logs' { 'console' }
        }
        $cliArgs = @('command', '--caller', 'plugin', '--skill', 'unity-cli', '--project-path', $projectRoot, (Resolve-PcgUnityCommand $cliName), '--json')
        if ($Tool -eq 'assets-find') {
            # Exact path is essential: the same folder can contain thousands of
            # historical HDA backups, which otherwise consume even a 1000-row cap.
            $exactHdaFilter = 'glob:' + $moduleConfig[$Module].Hda.Replace('\', '/')
            $searchOption = if ((Resolve-PcgUnityCommand $cliName) -eq 'asset find') { '--search-in' } else { '--search_in' }
            $cliArgs += @('--name', $exactHdaFilter, $searchOption,
                $InputObject.searchInFolders[0], '--limit', '20')
        }
        if ($Tool -eq 'console-get-logs') {
            $level = if ($InputObject.logTypeFilter -eq 'Error') { 'error' } else { 'warn' }
            $cliArgs += @('--level', $level, '--tail', '1000')
        }
        # A saved HDA triggers AssetDatabase import and can briefly reload the
        # Pipeline domain. Retry read-only queries while the same Editor starts
        # answering again; a persistent failure still fails the gate.
        $reply = $null
        $maxAttempts = 8
        for ($attempt = 1; $attempt -le $maxAttempts; $attempt++) {
            try {
                $rawReply = (& unity @cliArgs | Out-String)
                $candidate = Convert-PcgUnityReply $rawReply $LASTEXITCODE (@{
                    'editor-application-get-state'='editor'; 'scene-list-opened'='scenes'
                    'assets-find'='assets'; 'console-get-logs'='console'
                }[$Tool])
                if ($candidate.success) {
                    $reply = $candidate
                    break
                }
            }
            catch { }
            if ($attempt -lt $maxAttempts) { Start-Sleep -Seconds 3 }
        }
        if ($null -eq $reply) { throw "Pipeline command failed: $cliName after $maxAttempts attempts" }
        $data = $reply.data.result
        if ($Tool -eq 'assets-find' -and $data.truncated) {
            throw 'Exact HDA AssetDatabase lookup was unexpectedly truncated.'
        }
        $result = switch ($Tool) {
            'editor-application-get-state' { @{ IsPlaying = ($data.playMode -ne 'stopped'); IsPlayingOrWillChangePlaymode = ($data.playMode -ne 'stopped'); IsCompiling = $data.compiling; IsUpdating = $data.domainReloadInProgress } }
            # Pipeline 1.0 streams typed records as the result array; older
            # servers wrapped the same records in scenes/assets properties.
            'scene-list-opened' { if ($data.PSObject.Properties.Name -contains 'scenes') { @($data.scenes) } else { @($data) } }
            'assets-find' { if ($data.PSObject.Properties.Name -contains 'assets') { @($data.assets) } else { @($data) } }
            'console-get-logs' {
                if ($data.dropped) { throw 'Unity console response dropped diagnostics; cannot establish a complete regression snapshot.' }
                @($data.entries | Where-Object {
                    if ($InputObject.logTypeFilter -eq 'Error') { $_.logType -in @('Error','Exception','Assert') }
                    else { $_.logType -eq $InputObject.logTypeFilter }
                } | ForEach-Object { @{ LogType=$_.logType; Message=$_.message; Timestamp=$_.timestampUtc } })
            }
        }
        return @{ structured = @{ result = $result } }
    }
    $json = $InputObject | ConvertTo-Json -Depth 20 -Compress
    $inputPath = [System.IO.Path]::GetTempFileName()
    $previousErrorActionPreference = $ErrorActionPreference
    try {
        # Windows PowerShell pipes UTF-8 with a BOM to native stdin. The Unity
        # CLI accepts strict JSON and rejects that leading U+FEFF, so write an
        # explicit UTF-8-no-BOM payload instead.
        [System.IO.File]::WriteAllText(
            $inputPath,
            $json,
            [System.Text.UTF8Encoding]::new($false))
        $ErrorActionPreference = 'Continue'
        $raw = unity-mcp-cli run-tool $Tool --path $projectRoot --input-file $inputPath --raw 2>&1
        $exitCode = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $previousErrorActionPreference
        Remove-Item -LiteralPath $inputPath -Force -ErrorAction SilentlyContinue
    }
    if ($exitCode -ne 0) {
        throw "Unity MCP tool '$Tool' failed: $($raw -join [Environment]::NewLine)"
    }
    $lines = @($raw | ForEach-Object { ([string]$_).Trim() })
    $jsonLine = $lines |
        Where-Object { $_.StartsWith('{') -and $_.EndsWith('}') } |
        Select-Object -Last 1
    if ([string]::IsNullOrWhiteSpace($jsonLine)) {
        throw "Unity MCP tool '$Tool' returned no raw JSON: $($lines -join [Environment]::NewLine)"
    }
    try {
        return $jsonLine | ConvertFrom-Json
    }
    catch {
        throw "Unity MCP tool '$Tool' returned invalid JSON: $jsonLine"
    }
}

function Get-UnitySnapshot {
    $state = Invoke-UnityTool -Tool 'editor-application-get-state' -InputObject @{ nothing = '' }
    $scenes = Invoke-UnityTool -Tool 'scene-list-opened' -InputObject @{ nothing = '' }
    $assets = Invoke-UnityTool -Tool 'assets-find' -InputObject @{
        filter = ('glob:"{0}"' -f $moduleConfig[$Module].Hda.Replace('\', '/'))
        searchInFolders = @((Split-Path -Path $moduleConfig[$Module].Hda -Parent).Replace('\', '/'))
        maxResults = 20
    }
    $errors = Invoke-UnityTool -Tool 'console-get-logs' -InputObject @{
        maxEntries = 500
        logTypeFilter = 'Error'
        includeStackTrace = $false
        lastMinutes = 0
    }
    $warnings = Invoke-UnityTool -Tool 'console-get-logs' -InputObject @{
        maxEntries = 500
        logTypeFilter = 'Warning'
        includeStackTrace = $false
        lastMinutes = 0
    }
    return [ordered]@{
        editor = $state.structured.result
        scenes = @($scenes.structured.result)
        assets = @($assets.structured.result)
        diagnostics = @($errors.structured.result) + @($warnings.structured.result)
    }
}

function Get-UnityEditorState {
    $state = Invoke-UnityTool -Tool 'editor-application-get-state' -InputObject @{ nothing = '' }
    return $state.structured.result
}

function Get-DiagnosticSignatures {
    param($Snapshot)
    return @($Snapshot.diagnostics | ForEach-Object {
        # Houdini Engine recreates HAPI object IDs and its numbered instance
        # name on every import. Normalize only those volatile tokens so the
        # same historical warning remains the same exact diagnostic signature;
        # the node path and warning body still have to match byte-for-byte.
        $message = ([string]$_.Message) `
            -replace '\(ID:\s*\d+\)', '(ID:<dynamic>)' `
            -replace '\bCityRoad\d+\b', 'CityRoad<dynamic>'
        if ($message -match 'McpManagerClientHub|BufferedFileLogStorage') {
            # This separate pre-existing plugin logs the same authorization
            # failure again after each domain reload. Keep its body exact;
            # normalize only its clock stamp and per-connection GUID.
            $message = $message `
                -replace '\[\d{2}:\d{2}:\d{2}:\d{4}\]', '[time]' `
                -replace 'ConnectionManager\[[0-9a-fA-F-]{36}\]', 'ConnectionManager[<dynamic>]'
        }
        '{0}|{1}' -f $_.LogType, $message
    } | Sort-Object -Unique)
}

function Assert-UnityReady {
    param($Snapshot)
    $editor = $Snapshot.editor
    if ($editor.IsPlaying -or $editor.IsPlayingOrWillChangePlaymode) {
        throw 'Unity Editor must be in Edit mode for the regression gate.'
    }
    if ($editor.IsCompiling -or $editor.IsUpdating) {
        throw 'Unity Editor is compiling or refreshing the AssetDatabase.'
    }
}

function Assert-UnityAssetAndSceneReference {
    param($Snapshot)
    $expectedAsset = $moduleConfig[$Module].Hda.Replace('\', '/')
    $assetMatches = @($Snapshot.assets | Where-Object { $_.assetPath -eq $expectedAsset })
    if ($assetMatches.Count -ne 1) {
        throw "Unity AssetDatabase expected exactly one '$expectedAsset', found $($assetMatches.Count)."
    }
    $metaPath = Join-Path $projectRoot ($moduleConfig[$Module].Hda + '.meta')
    $scenePath = Join-Path $projectRoot $moduleConfig[$Module].Scene
    $guidMatch = Select-String -LiteralPath $metaPath -Pattern '^guid:\s*(\S+)' | Select-Object -First 1
    if (-not $guidMatch) {
        throw "Missing Unity GUID in $metaPath"
    }
    $guid = $guidMatch.Matches[0].Groups[1].Value
    if (-not (Select-String -LiteralPath $scenePath -SimpleMatch $guid -Quiet)) {
        throw "Scene '$($moduleConfig[$Module].Scene)' no longer references $expectedAsset ($guid)."
    }
}

function Assert-UnityAssetOnly {
    param($Snapshot)
    $expectedAsset = $moduleConfig[$Module].Hda.Replace('\', '/')
    $assetMatches = @($Snapshot.assets | Where-Object { $_.assetPath -eq $expectedAsset })
    if ($assetMatches.Count -ne 1) {
        throw "Unity AssetDatabase expected exactly one '$expectedAsset', found $($assetMatches.Count)."
    }
    $metaPath = Join-Path $projectRoot ($moduleConfig[$Module].Hda + '.meta')
    if (-not (Test-Path -LiteralPath $metaPath -PathType Leaf)) {
        throw "Unity did not create metadata for $expectedAsset"
    }
}

function Wait-UnityReady {
    $deadline = [DateTime]::UtcNow.AddSeconds(180)
    do {
        $editor = Get-UnityEditorState
        if (-not $editor.IsCompiling -and -not $editor.IsUpdating) {
            return Get-UnitySnapshot
        }
        Start-Sleep -Seconds 1
    } while ([DateTime]::UtcNow -lt $deadline)
    throw 'Unity did not finish compiling/importing within 180 seconds.'
}

if (-not (Test-Path -LiteralPath $HythonPath -PathType Leaf)) {
    throw "Missing hython executable: $HythonPath"
}
if (-not (Test-Path -LiteralPath $manifestPath -PathType Leaf)) {
    throw "Missing change manifest: $manifestPath"
}
if (-not (Get-Command unity-mcp-cli -ErrorAction SilentlyContinue)) {
    throw 'unity-mcp-cli is required for Unity post-save verification.'
}

$manifest = Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
if ($manifest.module -ne $Module) {
    throw "Manifest module '$($manifest.module)' does not match '$Module'."
}

if ($Module -eq 'CityRoad') {
    $cityRoadContractPath = Join-Path $projectRoot 'HoudiniProject\PCG_Track_21.0.440\scripts\contracts\cityroad_contract.json'
    $knownContracts = @((Get-Content -LiteralPath $cityRoadContractPath -Raw -Encoding UTF8 | ConvertFrom-Json).contract_ids)
}
elseif ($Module -eq 'Track') {
    $knownContracts = @('Track.All')
}
elseif ($Module -eq 'StreetBuilding') {
    $streetBuildingContractPath = Join-Path $projectRoot 'HoudiniProject\PCG_Track_21.0.440\scripts\contracts\streetbuilding_contract.json'
    $streetBuildingContract = Get-Content -LiteralPath $streetBuildingContractPath -Raw -Encoding UTF8 | ConvertFrom-Json
    $knownContracts = @($streetBuildingContract.contract_ids)
}
else {
    $knownContracts = @('Terrain.All')
}
$unknownContracts = @($manifest.required_contracts | Where-Object { $_ -notin $knownContracts })
if ($unknownContracts.Count -gt 0) {
    throw "Manifest contains unknown contract IDs:`n- $($unknownContracts -join "`n- ")"
}

$manifestIdentityBytes = [System.Text.Encoding]::UTF8.GetBytes($manifestPath.ToLowerInvariant())
$sha256 = [System.Security.Cryptography.SHA256]::Create()
try {
    $manifestIdentityHash = $sha256.ComputeHash($manifestIdentityBytes)
}
finally {
    $sha256.Dispose()
}
$manifestIdentity = ([System.BitConverter]::ToString($manifestIdentityHash) -replace '-', '').Substring(0, 16).ToLowerInvariant()
$pointerDirectory = Join-Path $projectRoot '.codex_tmp\regression\pointers'
$pointerPath = Join-Path $pointerDirectory ("{0}-{1}.txt" -f $Module, $manifestIdentity)

if ($Module -eq 'StreetBuilding') {
    Write-Step 'INFO' 'StreetBuilding regression uses direct Houdini RPC on 18811; 3055 service management is skipped.'
}
else {
    & (Join-Path $projectRoot '.agents\scripts\Ensure-HoudiniMcp.ps1') | Out-Host
}

function Invoke-StreetBuildingPipelineTests {
    param([string]$CandidateHda = 'Assets/PCG/HDA/City/StreetBuilding.hda', $Coverage)
    # One token per invocation, never per fixture. A blocked Editor can delay
    # cancellation, so the next fixture also checks this file before spawning.
    $harsRun = [guid]::NewGuid().ToString('N')
    $harsRoot = Join-Path $projectRoot '.codex_tmp/regression/streetbuilding-hars'
    $harsStart = Join-Path $harsRoot "$harsRun.started"
    $harsFinish = Join-Path $harsRoot "$harsRun.finished"
    $harsStop = Join-Path $harsRoot "$harsRun.stop"
    function Assert-StreetBuildingHarsRun {
        param([string]$AbortReason, [switch]$Accept)
        $started = [IO.File]::Exists($harsStart)
        if ($AbortReason -and $started -and -not [IO.File]::Exists($harsFinish) -and -not [IO.File]::Exists($harsStop)) {
            try {
                $writer = [IO.File]::Open($harsStop, 'CreateNew', 'Write', 'Read')
                try {
                    $bytes = [Text.Encoding]::UTF8.GetBytes($AbortReason)
                    $writer.Write($bytes, 0, $bytes.Length)
                } finally { $writer.Dispose() }
            } catch [IO.IOException] {
                if (-not [IO.File]::Exists($harsStop)) { throw }
            }
        }
        if ([IO.File]::Exists($harsStop)) {
            $reason = $harsStop
            try { $reason = [IO.File]::ReadAllText($harsStop).Trim() } catch { }
            # test cancel is Editor-wide. Never cancel after this run has finished.
            if ($started -and -not [IO.File]::Exists($harsFinish)) {
                try {
                    $cancelText = (& unity command --caller plugin --skill unity-cli --project-path $projectRoot --timeout 5 (Resolve-PcgUnityCommand 'cancel_tests') --json | Out-String)
                    $cancelled = Convert-PcgUnityReply $cancelText $LASTEXITCODE 'test_cancel'
                    if (-not $cancelled.success) { Write-Step 'WARN' 'Runner cancellation unconfirmed. HARS starts remain blocked.' }
                } catch { Write-Step 'WARN' "Runner cancellation failed: $_" }
            }
            throw "StreetBuilding stopped after a fatal HARS session failure ($harsRun): $reason"
        }
        # Real candidate/production runs carry coverage. The offline transport
        # probes exercise the same polling code without a Unity test assembly.
        if ($Accept -and $null -ne $Coverage -and (-not $started -or -not [IO.File]::Exists($harsFinish))) {
            throw "StreetBuilding HARS guard did not confirm completion of this run: $harsRun"
        }
    }
    $assembly = 'PCGBike.StreetBuilding.Tests.Editor'
    # Material-only styles: tests must not stage a rule source or rewrite HEU presets.

    # The Test Runner switches scenes. Houdini auto-Cook marks PCG_Building
    # dirty, which otherwise opens a blocking Save/Don't Save dialog. Preserve
    # the on-disk scene, then save the live scene through Pipeline before tests.
    $openText = (& unity command --caller plugin --skill unity-cli --project-path $projectRoot (Resolve-PcgUnityCommand 'list_open_scenes') --json | Out-String)
    $open = Convert-PcgUnityReply $openText $LASTEXITCODE 'scenes'
    if (-not $open.success) {
        throw 'Cannot inspect open Unity scenes before StreetBuilding tests.'
    }
    $openScenes = if ($open.data.result.PSObject.Properties.Name -contains 'scenes') { @($open.data.result.scenes) } else { @($open.data.result) }
    foreach ($scene in @($openScenes | Where-Object { $_.isDirty })) {
        if ($scene.path -ne 'Assets/PCG/Scenes/PCG_Building.unity') {
            throw "Refusing to switch away from unrelated dirty scene: $($scene.path)"
        }
        $source = Join-Path $projectRoot $scene.path
        if (-not (Test-Path -LiteralPath $source -PathType Leaf)) {
            throw "Dirty Unity scene has no on-disk source: $source"
        }
        $backups = Join-Path (Split-Path -Path $snapshotPath -Parent) 'unity-scene-autosave'
        [System.IO.Directory]::CreateDirectory($backups) | Out-Null
        $backup = Join-Path $backups ("PCG_Building-{0}-{1}.unity" -f
            (Get-Date -Format 'yyyyMMdd-HHmmss'), [guid]::NewGuid().ToString('N').Substring(0, 8))
        Copy-Item -LiteralPath $source -Destination $backup
        $savedText = (& unity command --caller plugin --skill unity-cli --project-path $projectRoot (Resolve-PcgUnityCommand 'save_scene') --path $scene.path --json | Out-String)
        $saved = Convert-PcgUnityReply $savedText $LASTEXITCODE 'save_scene'
        if (-not $saved.success -or ($saved.data.result.assetPath -and $saved.data.result.assetPath -ne $scene.path)) {
            throw "Failed to save dirty Unity scene before tests; disk backup: $backup"
        }
        Write-Step 'INFO' "Saved dirty PCG_Building before tests; previous disk state: $backup"
    }
    $cleanText = (& unity command --caller plugin --skill unity-cli --project-path $projectRoot (Resolve-PcgUnityCommand 'list_open_scenes') --json | Out-String)
    $clean = Convert-PcgUnityReply $cleanText $LASTEXITCODE 'scenes'
    $cleanScenes = if ($clean.data.result.PSObject.Properties.Name -contains 'scenes') { @($clean.data.result.scenes) } else { @($clean.data.result) }
    if (-not $clean.success -or
        @($cleanScenes | Where-Object { $_.isDirty }).Count -gt 0) {
        throw 'Unity scene remains dirty; refusing to start tests and open a save dialog.'
    }
    $discoveryText = (& unity command --caller plugin --skill unity-cli --project-path $projectRoot (Resolve-PcgUnityCommand 'list_tests') --mode editor --json | Out-String)
    $discovery = Convert-PcgUnityReply $discoveryText $LASTEXITCODE 'tests'
    if (-not $discovery.success) {
        throw 'StreetBuilding EditMode test discovery failed.'
    }
    $discoveredTests = if ($discovery.data.result.PSObject.Properties.Name -contains 'Tests') {
        @($discovery.data.result.Tests)
    } else { @($discovery.data.result) }
    $tests = @($discoveredTests | Where-Object { $_.Assembly -eq $assembly })
    if ($tests.Count -lt 4) {
        throw "StreetBuilding EditMode tests are missing: found $($tests.Count), expected at least 4."
    }
    # Both real passes must retain each fixture. The isolated polling probes
    # supply synthetic test names and do not run the project assembly.
    if ($null -ne $Coverage) {
        $names = @($tests | Where-Object { -not $_.Explicit } | ForEach-Object { $_.FullName } | Sort-Object -Unique)
        foreach ($fixture in $Coverage.minimum_per_fixture.PSObject.Properties) {
            $prefix = "PCGBike.Tests.$($fixture.Name)."
            $found = @($names | Where-Object { $_.StartsWith($prefix, [StringComparison]::Ordinal) }).Count
            if ($found -lt $fixture.Value) {
                throw "$($fixture.Name) has $found runnable tests, expected at least $($fixture.Value)."
            }
        }
        foreach ($case in $Coverage.required_cases) {
            if ("PCGBike.Tests.$case" -cnotin $names) { throw "Missing StreetBuilding EditMode case: $case" }
        }
    }
    # Arm the selected candidate/production definition and single-use run ID
    # only after scene and discovery checks. No rules are staged on scene roots.
    $literalPath = $CandidateHda.Replace('\','/') | ConvertTo-Json -Compress
    $contextCode = "UnityEditor.SessionState.SetString(`"PCG.StreetBuilding.ContractHda`", $literalPath); UnityEditor.SessionState.SetString(`"PCG.StreetBuilding.NextHarsRun`", `"$harsRun`"); return true;"
    if ($PSVersionTable.PSVersion.Major -lt 7) { $contextCode = $contextCode.Replace('"','\"') }
    $contextText = (& unity command --caller plugin --skill unity-cli --project-path $projectRoot (Resolve-PcgUnityCommand 'eval') --code $contextCode --json | Out-String)
    $context = Convert-PcgUnityReply $contextText $LASTEXITCODE 'eval'
    if (-not $context.success -or $context.data.result -ne $true) { throw ("Could not select test HDA definition: " + ($context.errors | ConvertTo-Json -Compress)) }

    # The Pipeline's synchronous Test Runner can hold the command endpoint
    # across a domain reload. Start its typed asynchronous job and poll status.
    $resultPath = Join-Path $env:USERPROFILE 'AppData\LocalLow\DefaultCompany\PCG_Bike_Unity\TestResults.xml'
    $previousResultWriteTime = [IO.File]::GetLastWriteTimeUtc($resultPath)
    $runStartedAt = [DateTime]::UtcNow
    $runCommand = Resolve-PcgUnityCommand 'run_tests'
    $filterOption = if ($runCommand -eq 'test run') { '--filter-type' } else { '--filter_type' }
    $asyncOption = if ($runCommand -eq 'test run') { '--async-tests' } else { '--async_tests' }
    $runText = (& unity command --caller plugin --skill unity-cli --project-path $projectRoot $runCommand --mode editor `
        $filterOption assembly --filter $assembly $asyncOption true --timeout 900 --json | Out-String)
    Assert-StreetBuildingHarsRun
    $reply = Convert-PcgUnityReply $runText $LASTEXITCODE 'test_run'
    if (-not $reply.success) {
        Assert-StreetBuildingHarsRun -AbortReason 'Pipeline test launch failed after HARS guard activation.'
        throw 'StreetBuilding Pipeline EditMode test invocation failed.'
    }
    $requiresFreshXml = [string]::IsNullOrWhiteSpace($runText)
    $verifiedXml = $false
    # Each integration case owns a native HARS process; allow startup/teardown
    # time without dropping any existing behavior assertions.
    $deadline = [DateTime]::UtcNow.AddSeconds(900)
    $status = $null
    $transportFailures = 0
    do {
        # XML guards below may continue for partial or stale files. Check here
        # as well so those branches cannot bypass the transport retry bound.
        if ($transportFailures -ge 3) {
            Assert-StreetBuildingHarsRun -AbortReason 'Pipeline test status unavailable after 3 attempts.'
            throw "StreetBuilding Pipeline EditMode test status failed after 3 read-only attempts: $pollError"
        }
        Start-Sleep -Seconds 1
        Assert-StreetBuildingHarsRun
        $poll = $null
        $pollError = $null
        try {
            $pollText = (& unity command --caller plugin --skill unity-cli --project-path $projectRoot --timeout 90 (Resolve-PcgUnityCommand 'test_status') --json | Out-String)
            $poll = Convert-PcgUnityReply $pollText $LASTEXITCODE 'test_status'
            if (-not $poll.success) { $pollError = $poll.errors -join ' ' }
        }
        catch { $pollError = $_.Exception.Message }
        Assert-StreetBuildingHarsRun
        if ($pollError) {
            $transportFailures++
            $status = [pscustomobject]@{ status = 'transport_unavailable' }
            Write-Step 'INFO' "Read-only test status unavailable ($transportFailures/3); checking only this run's complete XML."
        }
        else {
            $transportFailures = 0
            # Normalize the transport without changing behavior acceptance.
            $status = $poll.data.result
            if ($status -is [string]) { $status = $status | ConvertFrom-Json }
        }
        # A release can lose its completion callback across a domain reload.
        # A silent launch also needs XML so a previous completed job cannot pass.
        $waitingForXml = $status.status -in @('running', 'no_tests', 'transport_unavailable') -or
            ($requiresFreshXml -and $status.status -eq 'completed')
        if ($waitingForXml -and [DateTime]::UtcNow -ge $runStartedAt.AddSeconds(20)) {
            if (Test-Path -LiteralPath $resultPath -PathType Leaf) {
                $file = Get-Item -LiteralPath $resultPath
                if ($file.LastWriteTimeUtc -gt $previousResultWriteTime -and
                    $file.LastWriteTimeUtc -ge $runStartedAt.AddSeconds(-2)) {
                    # The writer truncates the file before replacing its XML.
                    # An incomplete read is not a result; keep polling the
                    # typed job and require the same complete acceptance below.
                    $resultText = Get-Content -LiteralPath $resultPath -Raw -Encoding UTF8
                    if ([string]::IsNullOrWhiteSpace($resultText)) { continue }
                    try { [xml]$xml = $resultText }
                    catch { continue }
                    if ($null -eq $xml.DocumentElement -or
                        $xml.DocumentElement.Name -ne 'test-run') { continue }
                    # A previous phase may have the same 90 passing cases.
                    # Require the run's own start-time as well as its fresh file.
                    $xmlStart = [DateTimeOffset]::MinValue
                    if (-not [DateTimeOffset]::TryParse($xml.'test-run'.GetAttribute('start-time'),
                        [System.Globalization.CultureInfo]::InvariantCulture,
                        [System.Globalization.DateTimeStyles]::AssumeUniversal, [ref]$xmlStart) -or
                        $xmlStart.UtcDateTime -lt $runStartedAt.AddSeconds(-2)) { continue }
                    $cases = @($xml.SelectNodes('//test-case'))
                    $actual = @($cases | ForEach-Object { $_.GetAttribute('fullname') } |
                        Sort-Object)
                    $expected = @($tests | ForEach-Object { $_.FullName } | Sort-Object)
                    $allPassed = $xml.'test-run'.GetAttribute('result') -eq 'Passed' -and
                        [int]$xml.'test-run'.GetAttribute('total') -eq $tests.Count -and
                        [int]$xml.'test-run'.GetAttribute('passed') -eq $tests.Count -and
                        [int]$xml.'test-run'.GetAttribute('failed') -eq 0 -and
                        [int]$xml.'test-run'.GetAttribute('skipped') -eq 0 -and
                        $cases.Count -eq $tests.Count -and
                        @($cases | Where-Object { $_.GetAttribute('result') -ne 'Passed' }).Count -eq 0 -and
                        (($actual -join '|') -eq ($expected -join '|'))
                    if ($allPassed) {
                        Assert-StreetBuildingHarsRun -Accept
                        if ($status.status -eq 'completed') {
                            $verifiedXml = $true
                            break
                        }
                        if ($status.status -eq 'running') {
                            $cancelText = (& unity command --caller plugin --skill unity-cli --project-path $projectRoot --timeout 90 (Resolve-PcgUnityCommand 'cancel_tests') --json | Out-String)
                            $cancelled = Convert-PcgUnityReply $cancelText $LASTEXITCODE 'test_cancel'
                            if (-not $cancelled.success) {
                                throw 'Pipeline result collector remained running and could not be reset.'
                            }
                        }
                        Write-Step 'PASS' "StreetBuilding EditMode XML contracts: $($cases.Count) passed; exact fresh run verified ($($status.status))"
                        return
                    }
                }
            }
        }
        if ($transportFailures -ge 3) {
            Assert-StreetBuildingHarsRun -AbortReason 'Pipeline test status unavailable after 3 attempts.'
            throw "StreetBuilding Pipeline EditMode test status failed after 3 read-only attempts: $pollError"
        }
    } while ($waitingForXml -and [DateTime]::UtcNow -lt $deadline)
    if ($waitingForXml -and $status.status -in @('running', 'transport_unavailable')) {
        Assert-StreetBuildingHarsRun -AbortReason 'Pipeline timed out before confirming test completion.'
    }
    Assert-StreetBuildingHarsRun
    if ($status.status -ne 'completed') {
        throw "StreetBuilding Pipeline EditMode tests ended with status '$($status.status)'."
    }
    if ($requiresFreshXml -and -not $verifiedXml) {
        throw 'StreetBuilding Pipeline silent test run has no fresh XML with the exact passing contracts.'
    }
    $summary = $status.summary
    if ($summary.total -ne $tests.Count -or $summary.passed -ne $tests.Count -or
        $summary.failed -ne 0 -or $summary.skipped -ne 0 -or $summary.inconclusive -ne 0) {
        $failures = @($status.results | Where-Object { $_.Status -ne 'Passed' } |
            ForEach-Object { "{0}: {1}" -f $_.FullName, $_.Message })
        throw "StreetBuilding Pipeline EditMode contracts failed: $($failures -join '; ')"
    }
    Assert-StreetBuildingHarsRun -Accept
    Write-Step 'PASS' "StreetBuilding Pipeline EditMode contracts: $($summary.passed) passed"
}

if ($Stage -eq 'Capture') {
    $taskSlug = (($manifest.task -replace '[^A-Za-z0-9_-]', '-') -replace '-+', '-').Trim('-')
    if ([string]::IsNullOrWhiteSpace($taskSlug)) { $taskSlug = 'task' }
    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    $snapshotPath = Join-Path $projectRoot (".codex_tmp\regression\{0}-{1}-{2}\baseline.json" -f $stamp, $Module, $taskSlug)
    Invoke-Hython -Arguments @(
        $gateScript, '--module', $Module, '--stage', 'capture',
        '--manifest', $manifestPath, '--project-root', $projectRoot,
        '--snapshot', $snapshotPath, '--host', $HoudiniHost, '--port', [string]$HoudiniPort)

    $unitySnapshot = Get-UnitySnapshot
    Assert-UnityReady -Snapshot $unitySnapshot
    if ($Module -ne 'StreetBuilding') {
        Assert-UnityAssetAndSceneReference -Snapshot $unitySnapshot
    }
    $unityBaselinePath = Join-Path (Split-Path -Path $snapshotPath -Parent) 'unity-baseline.json'
    [System.IO.Directory]::CreateDirectory((Split-Path -Path $unityBaselinePath -Parent)) | Out-Null
    [System.IO.File]::WriteAllText(
        $unityBaselinePath,
        ($unitySnapshot | ConvertTo-Json -Depth 50),
        [System.Text.UTF8Encoding]::new($false))
    [System.IO.Directory]::CreateDirectory($pointerDirectory) | Out-Null
    [System.IO.File]::WriteAllText(
        $pointerPath, $snapshotPath, [System.Text.UTF8Encoding]::new($false))
    Write-Step 'PASS' "Capture complete: $snapshotPath"
    exit 0
}

if (-not (Test-Path -LiteralPath $pointerPath -PathType Leaf)) {
    throw "No Capture pointer exists for this manifest: $pointerPath"
}
$snapshotPath = (Get-Content -LiteralPath $pointerPath -Raw -Encoding UTF8).Trim()
if (-not (Test-Path -LiteralPath $snapshotPath -PathType Leaf)) {
    throw "Capture snapshot is missing: $snapshotPath"
}

# StreetBuilding's contract explicitly validates only diagnostics emitted by
# this operation. LogCollector retains already-resolved import diagnostics, so
# comparing its unbounded cache to an earlier Capture would misclassify stale
# messages created during the asset-adaptation phase.
$verifyStartedAt = [DateTimeOffset]::Now

Invoke-Hython -Arguments @(
    $gateScript, '--module', $Module, '--stage', 'verify-fast',
    '--manifest', $manifestPath, '--project-root', $projectRoot,
    '--snapshot', $snapshotPath, '--host', $HoudiniHost, '--port', [string]$HoudiniPort)

if ($Stage -eq 'VerifyFast') {
    Write-Step 'PASS' "VerifyFast complete: $snapshotPath"
    exit 0
}

$persisted = $false
try {
    if ($Module -eq 'StreetBuilding') {
        # Execute the actual polling function against isolated transport/XML
        # fault fixtures before trusting it for the cumulative Editor run.
        $probeDirectory = Join-Path (Split-Path -Path $snapshotPath -Parent) (
            'pipeline-status-recovery-{0}' -f [guid]::NewGuid().ToString('N').Substring(0, 8))
        & powershell -NoProfile -ExecutionPolicy Bypass -File (
            Join-Path $PSScriptRoot 'Test-UnityPipelineStatusRecovery.ps1') -OutputDirectory $probeDirectory
        if ($LASTEXITCODE -ne 0) { throw 'Pipeline status recovery cumulative contracts failed.' }
        & powershell -NoProfile -ExecutionPolicy Bypass -File (
            Join-Path $PSScriptRoot 'Test-UnityPipelineCompatibility.ps1') -OutputDirectory (
            Join-Path (Split-Path -Path $snapshotPath -Parent) 'pipeline-typed-compatibility')
        if ($LASTEXITCODE -ne 0) { throw 'Pipeline typed compatibility cumulative contracts failed.' }
        # Export current Live edits and validate a disposable locked candidate
        # before any production definition/HIP save.
        Invoke-Hython -Arguments @(
            $streetBuildingValidator, '--project-root', $projectRoot,
            '--source', 'live-candidate', '--host', $HoudiniHost, '--port', [string]$HoudiniPort)
        $candidate = Get-Content -LiteralPath (Join-Path $projectRoot '.codex_tmp/regression/streetbuilding-validated-candidate.json') -Raw | ConvertFrom-Json
        if ($candidate.status -ne 'PASS' -or
            (Get-FileHash -LiteralPath $candidate.hda -Algorithm SHA256).Hash.ToLowerInvariant() -ne $candidate.sha256) {
            throw 'Validated candidate HDA hash changed before Unity tests.'
        }
        Invoke-StreetBuildingPipelineTests -CandidateHda $candidate.hda -Coverage $streetBuildingContract.unity_editmode
    }
    if ($Module -eq 'CityRoad') {
        Invoke-Hython -Arguments @(
            $cityRoadValidator, '--source', 'live', '--host', $HoudiniHost,
            '--port', [string]$HoudiniPort)
    }
    $houdiniFilePatterns = @($manifest.allowed_files | ForEach-Object { ([string]$_).Replace('\', '/') })
    $definitionWriteAllowed = @($houdiniFilePatterns | Where-Object { $moduleConfig[$Module].Hda -clike $_ }).Count -gt 0
    $hipWriteAllowed = @($houdiniFilePatterns | Where-Object { $moduleConfig[$Module].Hip -clike $_ }).Count -gt 0
    $persisted = $Module -notin @('CityRoad', 'StreetBuilding') -or ($definitionWriteAllowed -and $hipWriteAllowed)
    Invoke-Hython -Arguments @(
        $gateScript, '--module', $Module, '--stage', 'persist',
        '--manifest', $manifestPath, '--project-root', $projectRoot,
        '--snapshot', $snapshotPath, '--host', $HoudiniHost, '--port', [string]$HoudiniPort)

    if ($Module -eq 'CityRoad') {
        Invoke-Hython -Arguments @(
            $cityRoadValidator, '--source', 'fresh',
            '--hda', (Join-Path $projectRoot $moduleConfig[$Module].Hda),
            '--hip', (Join-Path $projectRoot $moduleConfig[$Module].Hip))
    }
    elseif ($Module -eq 'Track') {
        Invoke-Hython -Arguments @($trackValidator)
    }
    elseif ($Module -eq 'StreetBuilding') {
        Invoke-Hython -Arguments @(
            $streetBuildingValidator, '--project-root', $projectRoot,
            '--hda', (Join-Path $projectRoot $moduleConfig[$Module].Hda),
            '--hip', (Join-Path $projectRoot $moduleConfig[$Module].Hip))
    }
    else {
        Invoke-Hython -Arguments @(
            $terrainValidator, '--hip', (Join-Path $projectRoot $moduleConfig[$Module].Hip))
    }

    Invoke-UnityTool -Tool 'assets-refresh' -InputObject @{ options = 'ForceSynchronousImport' } | Out-Null
    $unityCurrent = Wait-UnityReady
    Assert-UnityReady -Snapshot $unityCurrent
    if ($Module -eq 'StreetBuilding') {
        Assert-UnityAssetOnly -Snapshot $unityCurrent
        Invoke-StreetBuildingPipelineTests -Coverage $streetBuildingContract.unity_editmode
        $unityCurrent = Wait-UnityReady
    }
    else {
        Assert-UnityAssetAndSceneReference -Snapshot $unityCurrent
    }

    $unityBaselinePath = Join-Path (Split-Path -Path $snapshotPath -Parent) 'unity-baseline.json'
    if (-not (Test-Path -LiteralPath $unityBaselinePath -PathType Leaf)) {
        throw "Unity Capture baseline is missing: $unityBaselinePath"
    }
    $unityBaseline = Get-Content -LiteralPath $unityBaselinePath -Raw -Encoding UTF8 | ConvertFrom-Json
    $baselineDiagnostics = @(Get-DiagnosticSignatures -Snapshot $unityBaseline)
    if ($Module -eq 'StreetBuilding') {
        $operationDiagnostics = [ordered]@{
            diagnostics = @($unityCurrent.diagnostics | Where-Object {
                [DateTimeOffset]::Parse([string]$_.Timestamp) -ge $verifyStartedAt
            })
        }
        $currentDiagnostics = @(Get-DiagnosticSignatures -Snapshot $operationDiagnostics)
    }
    else {
        $currentDiagnostics = @(Get-DiagnosticSignatures -Snapshot $unityCurrent)
    }
    # The separate pre-existing Unity MCP connector can repeat these exact
    # authorization and storage diagnostics on a domain reload. Houdini Engine
    # diagnostics and every other new warning remain fatal.
    $allowedUnityDiagnostics = if ($Module -eq 'StreetBuilding') { @(
        "Warning|<color=#ffaa00>warn:</color> [time] <color=#B4FF32>[AI]</color> <color=#48C9B0><b>McpManagerClientHub</b></color> ConnectionManager[<dynamic>] ExecuteHubMethodAsync Invocation of 'PerformVersionHandshake' was canceled on endpoint: /hub/mcp-server"
        "Error|<color=#ff6b6b>fail:</color> [time] <color=#B4FF32>[AI]</color> <color=#48C9B0><b>McpManagerClientHub</b></color> Server forcefully disconnected this plugin. Reason: Authorization failed. Token may be missing, invalid, or revoked."
        "Warning|<color=#ffaa00>warn:</color> [time] <color=#B4FF32>[AI]</color> <color=#48C9B0><b>McpManagerClientHub</b></color> Server rejected authorization. Firing OnAuthorizationRejected event."
        "Warning|<color=#ffaa00>warn:</color> [time] <color=#B4FF32>[AI]</color> <color=#48C9B0><b>McpManagerClientHub</b></color> ConnectionManager[<dynamic>] ExecuteHubMethodAsync Connection became inactive while invoking 'PerformVersionHandshake' on endpoint: /hub/mcp-server. Error: The 'InvokeCoreAsync' method cannot be called if the connection is not active"
        "Error|<color=#ff6b6b>fail:</color> [time] <color=#B4FF32>[AI]</color> <color=#48C9B0><b>McpManagerClientHub</b></color> McpManagerClientHub Version handshake failed: No response from server."
        "Warning|<color=#ffaa00>warn:</color> [time] <color=#B4FF32>[AI]</color> <color=#48C9B0><b>McpManagerClientHub</b></color> McpManagerClientHub Version handshake failed (1/3). Reason: Version handshake failed with null response."
        "Warning|<color=#ffaa00>warn:</color> [time] <color=#B4FF32>[AI]</color> <color=#85C1E2><b>BufferedFileLogStorage</b></color> Flush called but already disposed, ignored."
        "Warning|<color=#ffaa00>warn:</color> [time] <color=#B4FF32>[AI]</color> <color=#48C9B0><b>McpManagerClientHub</b></color> ConnectionManager[<dynamic>] EnsureConnection Connection not available and auto-reconnect disabled for endpoint: /hub/mcp-server"
    ) } else { @() }
    if ($Module -eq 'CityRoad') {
        # Historical empty helper during HEU reload, recorded before the direct
        # Prefab task: .codex_tmp/cityroad-building-controls/console-audit.json.
        # Exact signature after the existing HAPI-ID normalization; no pattern
        # filtering and no exemption for output nodes or other Cook warnings.
        $allowedUnityDiagnostics += (@(
            'Warning|Houdini Engine: Cooking finished with some warnings for asset: CityRoad<dynamic>'
            '    Object (ID:<dynamic>): /obj/CityRoad<dynamic>'
            ''
            '        Geo (ID:<dynamic>): /obj/CityRoad<dynamic>/CityRoadCore/CR_MAIN_PIPELINE'
            '        No geometry generated!'
            ''
        ) -join "`n")
    }
    if ($Module -eq 'StreetBuilding') {
        # Unity Package Manager fetch cancellation is present in the 2026-09-13
        # StreetBuilding Console baseline (parameter-simplification). Match the
        # complete editor-only diagnostic, including severity and both lines.
        $allowedUnityDiagnostics += "Error|[Package Manager Window] Error fetching package list.`nOperation cancelled"
    }
    $newDiagnostics = @($currentDiagnostics | Where-Object {
        $_ -notin $baselineDiagnostics -and $_ -notin $allowedUnityDiagnostics
    })
    if ($newDiagnostics.Count -gt 0) {
        throw "Unity produced new Console diagnostics:`n- $($newDiagnostics -join "`n- ")"
    }
    if ($Module -eq 'StreetBuilding' -and -not $persisted) {
        # 美术验收末尾再次核对受保护字节和 Live 范围，不触发恢复/重载已有现场。
        Invoke-Hython -Arguments @(
            $gateScript, '--module', $Module, '--stage', 'verify-fast',
            '--manifest', $manifestPath, '--project-root', $projectRoot,
            '--snapshot', $snapshotPath, '--host', $HoudiniHost, '--port', [string]$HoudiniPort)
        Invoke-Hython -Arguments @(
            $gateScript, '--module', $Module, '--stage', 'persist',
            '--manifest', $manifestPath, '--project-root', $projectRoot,
            '--snapshot', $snapshotPath, '--host', $HoudiniHost, '--port', [string]$HoudiniPort)
    }
    Write-Step 'PASS' "VerifyFull complete: $snapshotPath"
}
catch {
    $failure = $_
    if ($persisted) {
        Write-Step 'RESTORE' 'VerifyFull failed after persistence; restoring Capture HDA/HIP backup.'
        try {
            Invoke-Hython -Arguments @(
                $gateScript, '--module', $Module, '--stage', 'restore',
                '--manifest', $manifestPath, '--project-root', $projectRoot,
                '--snapshot', $snapshotPath, '--host', $HoudiniHost, '--port', [string]$HoudiniPort)
            Invoke-UnityTool -Tool 'assets-refresh' -InputObject @{ options = 'ForceSynchronousImport' } | Out-Null
        }
        catch {
            Write-Error "Automatic restore also failed: $_"
        }
    }
    throw $failure
}

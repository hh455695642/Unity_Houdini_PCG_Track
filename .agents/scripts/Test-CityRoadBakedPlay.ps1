param(
    [string]$ScenePath = 'Assets/PCG/Scenes/PCG_City_Test.unity',
    [string]$BakeRoot = '/CityRoad1_Bake'
)

$ErrorActionPreference = 'Stop'
$project = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '../..'))

function Invoke-Pipeline([string]$Command, [string[]]$Arguments = @()) {
    $output = & unity command --project-path $project --timeout 120 $Command @Arguments --json --result-only
    if ($LASTEXITCODE -ne 0) { throw ($output -join [Environment]::NewLine) }
    $output -join [Environment]::NewLine | ConvertFrom-Json
}

function Wait-ForPlayState([string]$Expected) {
    $deadline = [DateTime]::UtcNow.AddSeconds(45)
    do {
        if ((Invoke-Pipeline 'editor status').playMode -eq $Expected) { return }
        Start-Sleep -Seconds 1
    } while ([DateTime]::UtcNow -lt $deadline)
    throw "Unity did not reach $Expected."
}

$scene = @(Invoke-Pipeline 'scene list_open')
if ($scene.Count -ne 1 -or $scene[0].path -ne $ScenePath -or $scene[0].isDirty) {
    throw 'Open the saved CityRoad scene before the Bake Play Mode check.'
}
if ((Invoke-Pipeline 'editor status').playMode -ne 'stopped') {
    throw 'Unity is already in Play Mode.'
}
$cursor = Invoke-Pipeline 'console status'
try {
    Invoke-Pipeline 'editor.playmode start' | Out-Null
    Wait-ForPlayState 'playing'
    $bake = @(Invoke-Pipeline 'gameobject find' @('--hierarchy-path', $BakeRoot, '--include-inactive', 'false'))
    if ($bake.Count -ne 1) { throw 'Play Mode must contain exactly one active CityRoad Bake root.' }
}
finally {
    if ((Invoke-Pipeline 'editor status').playMode -ne 'stopped') {
        Invoke-Pipeline 'editor.playmode stop' | Out-Null
        Wait-ForPlayState 'stopped'
    }
}
$console = Invoke-Pipeline 'console get' @('--level', 'warn', '--since', [string]$cursor.cursor, '--since-session', $cursor.session)
if ($console.dropped -or $console.reset) { throw 'Unity Console cursor changed during the test.' }
$errors = @($console.entries | Where-Object { $_.logType -in 'Error', 'Exception', 'Assert' })
if ($errors.Count) { throw ($errors.message -join [Environment]::NewLine) }
[pscustomobject]@{ status = 'PASS'; scene = $ScenePath; bake = $BakeRoot; warnings = @($console.entries.message) }

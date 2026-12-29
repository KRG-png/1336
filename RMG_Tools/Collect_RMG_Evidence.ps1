param(
    [string]$GameRoot = (Get-Location).Path,
    [string]$MapPath = "",
    [string]$OutputRoot = $env:USERPROFILE
)

# Read-only evidence collector for the RMG neutral-placement investigation.
# It does not modify the game, archives, executable, or UserMODs.
# It writes only a new evidence folder and ZIP under OutputRoot.
# Windows PowerShell 5.1 compatible: do not combine Split-Path -LiteralPath
# with -Parent or -Leaf; use System.IO.Path and stream extraction instead.

$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.IO.Compression.FileSystem

function ConvertTo-GamePath([string]$Value) {
    if ([string]::IsNullOrWhiteSpace($Value)) { return "" }
    $path = ($Value -split "#")[0].Trim()
    $path = $path.Replace("\", "/").TrimStart([char]"/")
    if (@($path -split "/") -contains "..") { return "" }
    return $path
}

function ConvertTo-SafeName([string]$Value) {
    return ($Value -replace "[^A-Za-z0-9_.-]", "_")
}

$GameRoot = (Resolve-Path -LiteralPath $GameRoot).Path
$OutputRoot = (Resolve-Path -LiteralPath $OutputRoot).Path
if (-not $MapPath) {
    $MapPath = Join-Path $GameRoot "RMGTemp\CurrentMap\map.xdb"
}
if (-not (Test-Path -LiteralPath $MapPath -PathType Leaf)) {
    throw "Map not found: $MapPath. Pass its location with -MapPath."
}

$stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$outDir = Join-Path $OutputRoot "RMG_evidence_$stamp"
$filesRoot = Join-Path $outDir "files"
$null = New-Item -ItemType Directory -Force -Path $filesRoot
$reportPath = Join-Path $outDir "report.txt"
$report = @()
$report += "RMG evidence collector - read-only"
$report += "Created: $(Get-Date -Format o)"
$report += "Game root: $GameRoot"
$report += "Map: $MapPath"
$report += ""

$mapXml = [xml](Get-Content -LiteralPath $MapPath -Raw)
$required = @{}
$hrefNodes = @($mapXml.SelectNodes("//AdvMapMonster/Shared | //sRMGProps/InitialParams/Template"))
foreach ($node in $hrefNodes) {
    $path = ConvertTo-GamePath ($node.GetAttribute("href"))
    if ($path.EndsWith(".xdb", [System.StringComparison]::OrdinalIgnoreCase)) {
        $required[$path] = $true
    }
}
$required["RMG/Params/Default.xdb"] = $true
$required["GameMechanics/RefTables/RMGPresetTable.xdb"] = $true

$monsters = @($mapXml.SelectNodes("//AdvMapMonster"))
$positions = @{}
$slotCount = 0
foreach ($monster in $monsters) {
    $x = $monster.SelectSingleNode("Pos/x").InnerText
    $y = $monster.SelectSingleNode("Pos/y").InnerText
    $floor = $monster.SelectSingleNode("Floor").InnerText
    $positions["$x,$y,$floor"] = $true
    $slotCount++
    $slotCount += @($monster.SelectNodes("AdditionalStacks/Item")).Count
}
$seedNode = $mapXml.SelectSingleNode("//sRMGProps/RMGstartseed")
$templateNode = $mapXml.SelectSingleNode("//sRMGProps/InitialParams/Template")
$report += "Map baseline:"
$report += "  Seed: $(if ($seedNode) { $seedNode.InnerText } else { 'unknown' })"
$report += "  Template: $(if ($templateNode) { $templateNode.GetAttribute('href') } else { 'unknown' })"
$report += "  AdvMapMonster objects: $($monsters.Count)"
$report += "  Unique monster positions: $($positions.Count)"
$report += "  Army slots including AdditionalStacks: $slotCount"
$report += "  Required direct XDB paths: $($required.Count)"
$report += ""

$archives = @()
foreach ($directoryName in @("UserMODs", "Data")) {
    $directory = Join-Path $GameRoot $directoryName
    if (Test-Path -LiteralPath $directory -PathType Container) {
        $archives += @(Get-ChildItem -LiteralPath $directory -Recurse -File -ErrorAction SilentlyContinue |
            Where-Object { @(".pak", ".h5u", ".zip") -contains $_.Extension.ToLowerInvariant() })
    }
}
$archives = @($archives | Sort-Object FullName -Unique)
$foundSources = @{}
$archiveIndex = 0
$extractedCount = 0

$report += "Archives (UserMODs and Data):"
foreach ($archive in $archives) {
    $archiveIndex++
    $report += "  [$archiveIndex] $($archive.FullName)"
    $report += "      Size: $($archive.Length) bytes"
    try {
        $hash = (Get-FileHash -LiteralPath $archive.FullName -Algorithm SHA256).Hash
        $report += "      SHA256: $hash"
    } catch {
        $report += "      SHA256 error: $($_.Exception.Message)"
    }
}
if ($archives.Count -eq 0) { $report += "  None found" }
$report += ""

$archiveIndex = 0
foreach ($archive in $archives) {
    $archiveIndex++
    $zip = $null
    try {
        $zip = [System.IO.Compression.ZipFile]::OpenRead($archive.FullName)
        $lookup = @{}
        foreach ($entry in $zip.Entries) {
            if ($entry.FullName.EndsWith("/")) { continue }
            $path = ConvertTo-GamePath $entry.FullName
            if (-not $path) { continue }
            if (-not $lookup.ContainsKey($path)) { $lookup[$path] = $entry }
        }

        $selectedPaths = @($lookup.Keys | Where-Object {
            $path = $_
            $isRequired = $required.ContainsKey($path)
            $isRmgText = $path.StartsWith("RMG/", [System.StringComparison]::OrdinalIgnoreCase) -and
                $path -match "\.(xdb|txt|lua|xml)$"
            $isRequired -or $isRmgText
        } | Sort-Object)

        $safeArchiveName = ConvertTo-SafeName $archive.Name
        $archiveOut = Join-Path $filesRoot ("archive_{0:D3}_{1}" -f $archiveIndex, $safeArchiveName)
        foreach ($path in $selectedPaths) {
            $sourceStream = $null
            $destinationStream = $null
            try {
                $destination = [System.IO.Path]::Combine($archiveOut, $path.Replace("/", "\"))
                $parent = [System.IO.Path]::GetDirectoryName($destination)
                $null = [System.IO.Directory]::CreateDirectory($parent)
                $sourceStream = $lookup[$path].Open()
                $destinationStream = [System.IO.File]::Create($destination)
                $sourceStream.CopyTo($destinationStream)
                $extractedCount++
                if ($required.ContainsKey($path)) {
                    if (-not $foundSources.ContainsKey($path)) { $foundSources[$path] = @() }
                    $foundSources[$path] += $archive.FullName
                }
            } catch {
                $report += "EXTRACTION ERROR: $($archive.FullName) :: $path :: $($_.Exception.Message) :: $($_.InvocationInfo.PositionMessage)"
            } finally {
                if ($destinationStream) { $destinationStream.Dispose() }
                if ($sourceStream) { $sourceStream.Dispose() }
            }
        }
        $report += "Extracted from [$archiveIndex] $($archive.Name): $($selectedPaths.Count) selected files"
    } catch {
        $report += "ARCHIVE ERROR: $($archive.FullName) :: $($_.Exception.Message) :: $($_.InvocationInfo.PositionMessage)"
    } finally {
        if ($zip) { $zip.Dispose() }
    }
}

# Also collect loose RMG/MapObjects/GameMechanics XML files from the game,
# Data, UserMODs, and each immediate UserMODs subdirectory.
$looseBases = @($GameRoot)
foreach ($directoryName in @("Data", "UserMODs")) {
    $directory = Join-Path $GameRoot $directoryName
    if (Test-Path -LiteralPath $directory -PathType Container) {
        $looseBases += $directory
        $looseBases += @(Get-ChildItem -LiteralPath $directory -Directory -ErrorAction SilentlyContinue)
    }
}
$looseBases = @($looseBases | Sort-Object -Unique)
$looseIndex = 0
foreach ($base in $looseBases) {
    $basePath = if ($base -is [System.IO.DirectoryInfo]) { $base.FullName } else { [string]$base }
    $looseIndex++
    foreach ($topDirectory in @("RMG", "MapObjects", "GameMechanics")) {
        $sourceRoot = Join-Path $basePath $topDirectory
        if (-not (Test-Path -LiteralPath $sourceRoot -PathType Container)) { continue }
        $looseFiles = @(Get-ChildItem -LiteralPath $sourceRoot -Recurse -File -ErrorAction SilentlyContinue)
        foreach ($file in $looseFiles) {
            $relative = $file.FullName.Substring($basePath.Length).TrimStart([char]'\').Replace('\', '/')
            $path = ConvertTo-GamePath $relative
            $isRequired = $required.ContainsKey($path)
            $isRmgText = $path.StartsWith("RMG/", [System.StringComparison]::OrdinalIgnoreCase) -and
                $path -match "\.(xdb|txt|lua|xml)$"
            if (-not ($isRequired -or $isRmgText)) { continue }
            $safeBaseName = ConvertTo-SafeName ([System.IO.Path]::GetFileName($basePath))
            $destination = Join-Path $filesRoot "loose_${looseIndex}_${safeBaseName}"
            $destination = [System.IO.Path]::Combine($destination, $path.Replace("/", "\"))
            $parent = [System.IO.Path]::GetDirectoryName($destination)
            $null = [System.IO.Directory]::CreateDirectory($parent)
            try {
                Copy-Item -LiteralPath $file.FullName -Destination $destination -Force
                $extractedCount++
                if ($isRequired) {
                    if (-not $foundSources.ContainsKey($path)) { $foundSources[$path] = @() }
                    $foundSources[$path] += $file.FullName
                }
            } catch {
                $report += "LOOSE FILE ERROR: $($file.FullName) :: $($_.Exception.Message)"
            }
        }
    }
}

$report += ""
$report += "Required-path resolution:"
$missing = @()
foreach ($path in @($required.Keys | Sort-Object)) {
    if ($foundSources.ContainsKey($path)) {
        $report += "  FOUND: $path"
        foreach ($source in $foundSources[$path]) { $report += "    $source" }
    } else {
        $missing += $path
        $report += "  MISSING: $path"
    }
}
$report += "Missing required count: $($missing.Count)"
$report += "Total extracted files: $extractedCount"
$report += ""

$userModsRoot = Join-Path $GameRoot "UserMODs"
$report += "UserMODs inventory:"
if (Test-Path -LiteralPath $userModsRoot -PathType Container) {
    $modFiles = @(Get-ChildItem -LiteralPath $userModsRoot -Recurse -File -ErrorAction SilentlyContinue)
    foreach ($file in $modFiles) {
        $relative = $file.FullName.Substring($userModsRoot.Length).TrimStart([char]"\")
        $report += "  $relative | $($file.Length) bytes"
    }
    if ($modFiles.Count -eq 0) { $report += "  Empty" }
} else {
    $report += "  Directory not found"
}
$report += ""

$report += "Executable evidence:"
$exePaths = @{}
$exeCandidates = @(Get-ChildItem -LiteralPath $GameRoot -Recurse -File -Filter "H5_Game*.exe" -ErrorAction SilentlyContinue)
foreach ($exe in $exeCandidates) { $exePaths[$exe.FullName] = "candidate" }
$runningGames = @(Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.ProcessName -like "H5_Game*" })
foreach ($process in $runningGames) {
    try {
        if ($process.Path) { $exePaths[$process.Path] = "RUNNING PROCESS" }
    } catch {
        $report += "  Cannot read process path for PID $($process.Id): $($_.Exception.Message)"
    }
}
if ($runningGames.Count -eq 0) {
    $report += "  No running H5_Game process detected. Run this script while the game is running to identify the launched EXE."
}
foreach ($exePath in @($exePaths.Keys | Sort-Object)) {
    $report += "  $($exePaths[$exePath]): $exePath"
    try {
        $exe = Get-Item -LiteralPath $exePath
        $report += "    Size: $($exe.Length) bytes"
        $report += "    SHA256: $((Get-FileHash -LiteralPath $exePath -Algorithm SHA256).Hash)"
    } catch {
        $report += "    Hash error: $($_.Exception.Message)"
    }
}

$report | Out-File -LiteralPath $reportPath -Encoding UTF8
$zipPath = Join-Path $OutputRoot "RMG_evidence_$stamp.zip"
[System.IO.Compression.ZipFile]::CreateFromDirectory(
    $outDir,
    $zipPath,
    [System.IO.Compression.CompressionLevel]::Optimal,
    $false
)
$zipSizeMB = [math]::Round((Get-Item -LiteralPath $zipPath).Length / 1MB, 2)
""
"Evidence folder: $outDir"
"Report: $reportPath"
"ZIP: $zipPath ($zipSizeMB MB)"
"Missing required paths: $($missing.Count)"
if ((Get-Item -LiteralPath $zipPath).Length -gt 24MB) {
    "WARNING: ZIP exceeds GitHub's usual 25 MB web-upload limit. Send report.txt instead or ask for a smaller targeted collection."
}

# Translate a patent from the "translation" folder on the Desktop into the "Out" folder.
#
# Run from PowerShell, inside this project folder:
#     powershell -ExecutionPolicy Bypass -File .\translate.ps1
#
# It asks for the input file and the output name. Nothing else needs typing.

$ErrorActionPreference = 'Stop'

$desktop = [Environment]::GetFolderPath('Desktop')
$inDir   = Join-Path $desktop 'translation'
$outDir  = Join-Path $desktop 'Out'
$exts    = @('.pdf', '.docx')   # input and output formats

New-Item -ItemType Directory -Force -Path $inDir, $outDir | Out-Null
Set-Location $PSScriptRoot

# Work offline when the model is already downloaded (no network calls at all).
$modelDir = Join-Path $HOME '.cache\huggingface\hub\models--Helsinki-NLP--opus-mt-en-de\snapshots'
if (Test-Path $modelDir) {
    $env:HF_HUB_OFFLINE = '1'
    $env:TRANSFORMERS_OFFLINE = '1'
}

while ($true) {
    $files = @(Get-ChildItem -Path $inDir -File | Where-Object { $exts -contains $_.Extension.ToLower() } | Sort-Object Name)
    if ($files.Count -eq 0) {
        Write-Host ''
        Write-Host "No files to translate. Put a PDF or Word file into: $inDir" -ForegroundColor Yellow
        exit 1
    }

    Write-Host ''
    Write-Host "Files in ${inDir}:" -ForegroundColor Cyan
    for ($i = 0; $i -lt $files.Count; $i++) {
        Write-Host ('  {0}. {1}' -f ($i + 1), $files[$i].Name)
    }

    # --- input: a number from the list, or a file name (extension optional)
    $inFile = $null
    while ($null -eq $inFile) {
        $answer = (Read-Host 'Input file (number or name)').Trim().Trim('"')
        if ($answer -match '^\d+$' -and [int]$answer -ge 1 -and [int]$answer -le $files.Count) {
            $inFile = $files[[int]$answer - 1]
        } else {
            $inFile = $files | Where-Object { $_.Name -ieq $answer -or $_.BaseName -ieq $answer } | Select-Object -First 1
        }
        if ($null -eq $inFile) { Write-Host '  Not found. Type a number from the list or the file name.' -ForegroundColor Yellow }
    }

    # --- output: a name ending in .pdf or .docx; ".pdf" is added if missing
    $default = $inFile.BaseName + '.de'
    $outName = (Read-Host "Output name, end with .docx for Word (Enter for '$default.pdf')").Trim().Trim('"')
    if ($outName -eq '') { $outName = $default }
    $outName = [IO.Path]::GetFileName($outName)
    if ($exts -notcontains [IO.Path]::GetExtension($outName).ToLower()) { $outName = $outName + '.pdf' }
    $outPath = Join-Path $outDir $outName

    if (Test-Path $outPath) {
        $ow = Read-Host "  '$outName' already exists in Out. Overwrite? (y/n)"
        if ($ow -notmatch '^[yY]') { continue }
    }

    Write-Host ''
    Write-Host "Translating $($inFile.Name) ... (this can take several minutes)" -ForegroundColor Cyan
    & uv run patent-de translate $inFile.FullName -o $outPath
    if ($LASTEXITCODE -eq 0 -and (Test-Path $outPath)) {
        Write-Host "Done: $outPath" -ForegroundColor Green
    } else {
        Write-Host 'Translation failed. See the messages above.' -ForegroundColor Red
    }

    $again = Read-Host 'Translate another file? (y/n)'
    if ($again -notmatch '^[yY]') { break }
}

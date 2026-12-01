# v31 step 2: let Word build the TOC (ASCII-only script; paths via env vars)
$ErrorActionPreference = "Stop"
$docx = $env:DOCX_PATH
$pdf  = $env:PDF_PATH
if (-not $docx -or -not (Test-Path -LiteralPath $docx)) { throw "DOCX_PATH missing: $docx" }

$word = New-Object -ComObject Word.Application
$word.Visible = $false
$word.DisplayAlerts = 0
try {
    $doc = $word.Documents.Open($docx, $false, $false)
    $tocField = $null
    foreach ($f in $doc.Fields) {
        if ($f.Code.Text -match "TOC") { $tocField = $f; break }
    }
    if (-not $tocField) { throw "TOC field not found" }
    $rng = $tocField.Result
    $tocField.Delete() | Out-Null
    $rng.Collapse(1) | Out-Null
    $toc = $doc.TablesOfContents.Add($rng, $false, 1, 3, $false, "", $true, $true, "", $true, $true, $true)

    $sizes = @{1 = 10.5; 2 = 10.5; 3 = 10}
    foreach ($s in $doc.Styles) {
        if ($s.NameLocal -match "^(TOC|\u76EE\u5F55)\s*([1-3])$") {
            $lvl = [int]$Matches[2]
            try {
                $s.Font.Name = $env:TOC_FONT
                $s.Font.NameFarEast = $env:TOC_FONT
                $s.Font.NameAscii = $env:TOC_FONT
                $s.Font.Size = $sizes[$lvl]
                $s.Font.Bold = ($lvl -eq 1)
                $s.ParagraphFormat.LeftIndent = $word.CentimetersToPoints(($lvl - 1) * 0.8)
                $s.ParagraphFormat.SpaceBefore = $word.CentimetersToPoints(0)
                $s.ParagraphFormat.SpaceAfter = $word.CentimetersToPoints(0.15)
                $s.ParagraphFormat.TabStops.ClearAll()
                $s.ParagraphFormat.TabStops.Add($word.CentimetersToPoints(16.8), 2, 1) | Out-Null
            } catch { Write-Output ("style skip: " + $s.NameLocal) }
        }
    }
    $toc.Update()
    $doc.Fields.Update() | Out-Null
    $doc.Repaginate()
    $pages = $doc.ComputeStatistics(2)
    $entries = $toc.Entries.Count
    $doc.Save()
    $doc.ExportAsFixedFormat($pdf, 17)
    $doc.Close($false)
    Write-Output ("TOC_ENTRIES=" + $entries)
    Write-Output ("PAGES=" + $pages)
} finally {
    $word.Quit()
    [System.Runtime.Interopservices.Marshal]::ReleaseComObject($word) | Out-Null
}

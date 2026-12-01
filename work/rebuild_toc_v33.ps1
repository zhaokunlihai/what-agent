# v33: rebuild TOC only (no style changes; existing toc styles are reused)
$ErrorActionPreference = "Stop"
$docx = $env:DOCX_PATH
$pdf  = $env:PDF_PATH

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
    $toc.Update()
    $doc.Repaginate()
    $pages = $doc.ComputeStatistics(2)
    $doc.Save()
    $doc.ExportAsFixedFormat($pdf, 17)
    $doc.Close($false)
    Write-Output ("PAGES=" + $pages)
} finally {
    $word.Quit()
    [System.Runtime.Interopservices.Marshal]::ReleaseComObject($word) | Out-Null
}

# v31 polish v2: compact TOC styles (ASCII-only, fewer COM calls, screen updates off)
$ErrorActionPreference = "Stop"
$docx = $env:DOCX_PATH
$pdf  = $env:PDF_PATH
$font = $env:TOC_FONT

$word = New-Object -ComObject Word.Application
$word.Visible = $false
$word.DisplayAlerts = 0
$word.ScreenUpdating = $false
try {
    $doc = $word.Documents.Open($docx, $false, $false)
    Write-Output "opened"
    if ($doc.TablesOfContents.Count -lt 1) { throw "TOC not found" }
    $toc = $doc.TablesOfContents.Item(1)

    $names = @("toc 1", "toc 2", "toc 3", "TOC 1", "TOC 2", "TOC 3")
    $seen = @{}
    foreach ($name in $names) {
        try { $s = $doc.Styles.Item($name) } catch { continue }
        if ($seen.ContainsKey($s.NameLocal)) { continue }
        $seen[$s.NameLocal] = $true
        $lvl = 1
        if ($s.NameLocal -match "([1-3])$") { $lvl = [int]$Matches[1] }
        try {
            $s.Font.NameFarEast = $font
            $s.Font.NameAscii = $font
            $s.Font.Name = $font
            $s.Font.Bold = $false
            if ($lvl -eq 1) {
                $s.Font.Size = 10.5
                $s.ParagraphFormat.LeftIndent = $word.CentimetersToPoints(0)
                $s.ParagraphFormat.SpaceBefore = $word.CentimetersToPoints(0)
                $s.ParagraphFormat.SpaceAfter = $word.CentimetersToPoints(0.05)
            } else {
                $s.Font.Size = 10
                $s.ParagraphFormat.LeftIndent = $word.CentimetersToPoints(0.8 * ($lvl - 1))
                $s.ParagraphFormat.SpaceBefore = $word.CentimetersToPoints(0)
                $s.ParagraphFormat.SpaceAfter = $word.CentimetersToPoints(0)
            }
            $s.ParagraphFormat.LineSpacingRule = 0
            Write-Output ("styled " + $s.NameLocal)
        } catch { Write-Output ("style skip: " + $s.NameLocal) }
    }

    $color = 31 + (56 * 256) + (100 * 65536)
    foreach ($p in $toc.Range.Paragraphs) {
        $t = $p.Range.Text.Trim()
        if ($t -match "^\u7B2C.*\u90E8\u5206") {
            $p.Range.Font.Bold = $true
            $p.Range.Font.Color = $color
            $p.Range.ParagraphFormat.SpaceBefore = $word.CentimetersToPoints(0.35)
        }
    }
    Write-Output "parts highlighted"

    $doc.Repaginate()
    $toc.Update()
    Write-Output "toc updated"
    $pages = $doc.ComputeStatistics(2)
    $entries = $toc.Entries.Count
    $doc.Save()
    Write-Output "saved"
    $doc.ExportAsFixedFormat($pdf, 17)
    Write-Output "pdf exported"
    $doc.Close($false)
    Write-Output ("TOC_ENTRIES=" + $entries)
    Write-Output ("PAGES=" + $pages)
} finally {
    $word.Quit()
    [System.Runtime.Interopservices.Marshal]::ReleaseComObject($word) | Out-Null
}

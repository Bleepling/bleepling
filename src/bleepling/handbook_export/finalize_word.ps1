param(
    [Parameter(Mandatory = $true)][string]$DocxPath,
    [Parameter(Mandatory = $true)][string]$Title,
    [string]$PdfPath = "",
    [string]$OutlinePath = ""
)

$ErrorActionPreference = "Stop"
$word = $null
$document = $null

function WordColor([int]$Red, [int]$Green, [int]$Blue) {
    return $Red + ($Green * 256) + ($Blue * 65536)
}

try {
    $word = New-Object -ComObject Word.Application
    $word.Visible = $false
    $word.DisplayAlerts = 0
    $document = $word.Documents.Open((Resolve-Path -LiteralPath $DocxPath).Path, $false, $false, $false)

    $styleTokens = @(
        @(-1, "Calibri", 11, (WordColor 29 39 51), $false, 0, 6, 13.75),
        @(-2, "Calibri", 16, (WordColor 46 116 181), $true, 18, 10, 16),
        @(-3, "Calibri", 13, (WordColor 46 116 181), $true, 14, 7, 13),
        @(-4, "Calibri", 12, (WordColor 31 77 120), $true, 10, 5, 12)
    )
    foreach ($token in $styleTokens) {
        try {
            $style = $document.Styles.Item([int]$token[0])
            $style.Font.Name = [string]$token[1]
            $style.Font.Size = [double]$token[2]
            $style.Font.Color = [int]$token[3]
            $style.Font.Bold = [bool]$token[4]
            $style.ParagraphFormat.SpaceBefore = [double]$token[5]
            $style.ParagraphFormat.SpaceAfter = [double]$token[6]
            $style.ParagraphFormat.LineSpacingRule = 5
            $style.ParagraphFormat.LineSpacing = [double]$token[7]
            $style.ParagraphFormat.KeepWithNext = ([int]$token[0] -ne -1)
        } catch {}
    }

    foreach ($section in $document.Sections) {
        # Auch beim PDF-Export prüft Word die Einstellung PaperSize anhand des aktuellen Druckers.
        try { $section.PageSetup.PaperSize = 7 } catch [System.Runtime.InteropServices.COMException] {
            # Lehnt der Drucker A4 ab, bleiben die Seitenmaße des Dokuments erhalten.
        }
        $section.PageSetup.TopMargin = 56.7
        $section.PageSetup.BottomMargin = 56.7
        $section.PageSetup.LeftMargin = 62.4
        $section.PageSetup.RightMargin = 62.4
        $section.PageSetup.HeaderDistance = 28.35
        $section.PageSetup.FooterDistance = 28.35
        $section.PageSetup.DifferentFirstPageHeaderFooter = $false
        $section.PageSetup.OddAndEvenPagesHeaderFooter = $false
    }
    $document.Content.LanguageID = 1031
    $document.Content.NoProofing = $false
    if ($document.Paragraphs.Count -gt 0) {
        $first = $document.Paragraphs.Item(1).Range
        try { $first.Style = $document.Styles.Item(-63) } catch {}
        $first.Font.Name = "Calibri"
        $first.Font.Size = 24
        $first.Font.Color = WordColor 31 77 120
        $first.Font.Bold = $true
        $first.ParagraphFormat.SpaceAfter = 12
    }
    try { $document.RemoveDocumentInformation(99) } catch {}
    try { $document.BuiltInDocumentProperties.Item("Title").Value = $Title } catch {}
    try { $document.BuiltInDocumentProperties.Item("Author").Value = "" } catch {}
    try { $document.BuiltInDocumentProperties.Item("Last Author").Value = "" } catch {}

    $headingIndex = $null
    for ($index = 1; $index -le $document.Paragraphs.Count; $index++) {
        $text = $document.Paragraphs.Item($index).Range.Text.Trim("`r", "`a", " ")
        if ($text -eq "Inhaltsverzeichnis") {
            $headingIndex = $index
            break
        }
    }
    if ($null -eq $headingIndex) {
        throw "Der Abschnitt 'Inhaltsverzeichnis' wurde im DOCX-Export nicht gefunden."
    }

    $nextHeadingStart = $document.Content.End
    for ($index = $headingIndex + 1; $index -le $document.Paragraphs.Count; $index++) {
        $paragraph = $document.Paragraphs.Item($index)
        $text = $paragraph.Range.Text.Trim("`r", "`a", " ")
        if ($text -and ([int]$paragraph.OutlineLevel -lt 10)) {
            $nextHeadingStart = $paragraph.Range.Start
            break
        }
    }
    $tocHeading = $document.Paragraphs.Item($headingIndex)
    if ($tocHeading.Range.End -lt $nextHeadingStart) {
        $document.Range($tocHeading.Range.End, $nextHeadingStart).Delete()
    }
    while ($document.TablesOfContents.Count -gt 0) {
        $document.TablesOfContents.Item(1).Delete()
    }
    try { $tocHeading.Range.Style = $document.Styles.Item(-1) } catch {}
    # Die Überschrift des Inhaltsverzeichnisses darf im neuen Word-Verzeichnis nicht selbst als Eintrag erscheinen.
    $tocHeading.OutlineLevel = 10
    $tocHeading.Range.Font.Name = "Calibri"
    $tocHeading.Range.Font.Size = 16
    $tocHeading.Range.Font.Bold = $true
    $tocHeading.Range.Font.Color = WordColor 46 116 181
    $insertAt = $tocHeading.Range.Duplicate
    $insertAt.Collapse(0)
    $insertAt.InsertParagraphAfter()
    $insertAt.Collapse(0)
    $null = $document.TablesOfContents.Add($insertAt, $true, 1, 4, $false, "", $true, $true, "", $true, $true, $true)

    foreach ($section in $document.Sections) {
        foreach ($header in $section.Headers) {
            $header.LinkToPrevious = $false
            $header.Range.Text = $Title
            $header.Range.Font.Name = "Calibri"
            $header.Range.Font.Size = 9
            $header.Range.Font.Color = WordColor 90 103 115
            $header.Range.ParagraphFormat.Alignment = 0
        }
        foreach ($footer in $section.Footers) {
            $footer.LinkToPrevious = $false
            $footer.Range.Text = ""
            $footer.Range.Font.Name = "Calibri"
            $footer.Range.Font.Size = 9
            $footer.Range.Font.Color = WordColor 90 103 115
            $footer.Range.ParagraphFormat.Alignment = 2
            $footer.Range.Select()
            $selection = $word.Selection
            $selection.Collapse(0)
            $selection.TypeText("Seite ")
            $null = $selection.Fields.Add($selection.Range, -1, "PAGE", $true)
            $selection.Collapse(0)
            $selection.TypeText(" von ")
            $null = $selection.Fields.Add($selection.Range, -1, "NUMPAGES", $true)
        }
    }

    $document.Repaginate()
    foreach ($toc in $document.TablesOfContents) { $toc.Update() }
    foreach ($section in $document.Sections) {
        foreach ($header in $section.Headers) { try { $header.Range.Fields.Update() } catch {} }
        foreach ($footer in $section.Footers) { try { $footer.Range.Fields.Update() } catch {} }
    }
    $document.Save()
    if ($PdfPath) {
        $absolutePdf = [System.IO.Path]::GetFullPath($PdfPath)
        if ($OutlinePath) {
            $outline = @()
            for ($index = 2; $index -le $document.Paragraphs.Count; $index++) {
                $paragraph = $document.Paragraphs.Item($index)
                $text = $paragraph.Range.Text.Trim("`r", "`a", " ")
                $level = [int]$paragraph.OutlineLevel
                if ($text -and $text -ne "Inhaltsverzeichnis" -and $level -ge 1 -and $level -le 9) {
                    $page = [int]$paragraph.Range.Information(3)
                    $outline += [PSCustomObject]@{ title = $text; level = $level; page = $page }
                }
            }
            $outline | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $OutlinePath -Encoding UTF8
        }
        $document.ExportAsFixedFormat($absolutePdf, 17)
        if (-not (Test-Path -LiteralPath $absolutePdf)) {
            $document.SaveAs2($absolutePdf, 17)
        }
        if (-not (Test-Path -LiteralPath $absolutePdf)) {
            throw "Microsoft Word hat auch über den zweiten PDF-Weg keine Datei erzeugt: $absolutePdf"
        }
    }
}
finally {
    if ($null -ne $document) { try { $document.Close($false) } catch {} }
    if ($null -ne $word) { try { $word.Quit() } catch {} }
    if ($null -ne $document) { [void][Runtime.InteropServices.Marshal]::ReleaseComObject($document) }
    if ($null -ne $word) { [void][Runtime.InteropServices.Marshal]::ReleaseComObject($word) }
    [GC]::Collect()
    [GC]::WaitForPendingFinalizers()
}

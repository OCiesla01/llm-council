# Agora - build scripts\agora-v2.ico from frontend\public\icon.png.
#
# Writes a multi-size .ico (16..256 px) with PNG-compressed entries, using
# System.Drawing only. Run: powershell -NoProfile -ExecutionPolicy Bypass -File scripts\make-icon.ps1

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing

$RepoRoot = Split-Path -Parent $PSScriptRoot
$Source = Join-Path $RepoRoot 'frontend\public\icon.png'
$Target = Join-Path $PSScriptRoot 'agora-v2.ico'
$Sizes = @(16, 24, 32, 48, 64, 128, 256)

$src = [System.Drawing.Image]::FromFile($Source)
$entries = @()
try {
    foreach ($size in $Sizes) {
        $bmp = New-Object System.Drawing.Bitmap($size, $size, [System.Drawing.Imaging.PixelFormat]::Format32bppArgb)
        $g = [System.Drawing.Graphics]::FromImage($bmp)
        try {
            $g.CompositingQuality = [System.Drawing.Drawing2D.CompositingQuality]::HighQuality
            $g.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
            $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::HighQuality
            $g.PixelOffsetMode = [System.Drawing.Drawing2D.PixelOffsetMode]::HighQuality
            $g.Clear([System.Drawing.Color]::Transparent)
            $attrs = New-Object System.Drawing.Imaging.ImageAttributes
            $attrs.SetWrapMode([System.Drawing.Drawing2D.WrapMode]::TileFlipXY)
            $rect = New-Object System.Drawing.Rectangle(0, 0, $size, $size)
            $g.DrawImage($src, $rect, 0, 0, $src.Width, $src.Height, [System.Drawing.GraphicsUnit]::Pixel, $attrs)
        } finally {
            $g.Dispose()
        }
        $ms = New-Object System.IO.MemoryStream
        $bmp.Save($ms, [System.Drawing.Imaging.ImageFormat]::Png)
        $bmp.Dispose()
        $entries += , @{ Size = $size; Data = $ms.ToArray() }
        $ms.Dispose()
    }
} finally {
    $src.Dispose()
}

$out = New-Object System.IO.MemoryStream
$w = New-Object System.IO.BinaryWriter($out)
# ICONDIR: reserved, type 1 (icon), count
$w.Write([UInt16]0)
$w.Write([UInt16]1)
$w.Write([UInt16]$entries.Count)
$offset = 6 + 16 * $entries.Count
foreach ($e in $entries) {
    # ICONDIRENTRY: width, height (0 = 256), colors, reserved, planes, bpp, size, offset
    $dim = if ($e.Size -ge 256) { 0 } else { $e.Size }
    $w.Write([Byte]$dim)
    $w.Write([Byte]$dim)
    $w.Write([Byte]0)
    $w.Write([Byte]0)
    $w.Write([UInt16]1)
    $w.Write([UInt16]32)
    $w.Write([UInt32]$e.Data.Length)
    $w.Write([UInt32]$offset)
    $offset += $e.Data.Length
}
foreach ($e in $entries) { $w.Write($e.Data) }
$w.Flush()
[System.IO.File]::WriteAllBytes($Target, $out.ToArray())
$w.Dispose()

Write-Output "Wrote $Target ($($entries.Count) sizes: $($Sizes -join ', '))"

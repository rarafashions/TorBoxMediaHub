<#
.SYNOPSIS
Sinkronkan file publikasi dari repo pengembangan ke repo publikasi.

.DESCRIPTION
Daftar file publikasi diambil dari repo publikasi itu sendiri (git ls-tree),
sehingga file privat - tests/, docs/*.md, catatan rilis, dan salinan liar -
tidak pernah ikut tersalin. Tanpa -Apply skrip hanya melaporkan; dengan -Apply
file yang berbeda disalin.

Parameter -PublicRepo dapat diarahkan ke clone uji, misalnya C:\TMH-Test.

.EXAMPLE
.\publish.ps1
.\publish.ps1 -Apply
.\publish.ps1 -Apply -PublicRepo C:\TMH-Test
#>
[CmdletBinding()]
param(
    [string]$PublicRepo = 'C:\TorBoxMediaHub',
    [switch]$Apply
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$devRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$devRoot = (Resolve-Path -LiteralPath $devRoot).Path
$PublicRepo = (Resolve-Path -LiteralPath $PublicRepo).Path

function Invoke-Git {
    param([string]$Repo, [string[]]$GitArgs)
    $output = & git -C $Repo @GitArgs 2>&1
    if ($LASTEXITCODE -ne 0) {
        throw ("git {0} gagal di {1}`n{2}" -f ($GitArgs -join ' '), $Repo, ($output -join "`n"))
    }
    return @($output)
}

function Get-BlobHash {
    param([string]$Repo, [string]$Path)
    $lines = @(Invoke-Git $Repo @('hash-object', '--', $Path))
    $hash = $lines | Where-Object { $_ -match '^[0-9a-f]{40}$' } | Select-Object -First 1
    if (-not $hash) { throw "Tidak dapat menghitung hash untuk $Path" }
    return [string]$hash
}

if (-not (Test-Path -LiteralPath (Join-Path $devRoot '.git'))) {
    throw "Repo pengembangan tidak ditemukan di $devRoot"
}
if (-not (Test-Path -LiteralPath (Join-Path $PublicRepo '.git'))) {
    throw "Repo publikasi tidak ditemukan di $PublicRepo"
}

Write-Host "Sumber : $devRoot"
Write-Host "Tujuan : $PublicRepo"
if ($Apply) { Write-Host "Mode   : APPLY (file disalin)" } else { Write-Host "Mode   : PREVIEW (belum menyalin)" }
Write-Host ''

$dirty = @(Invoke-Git $PublicRepo @('status', '--porcelain'))
if ($dirty.Count -gt 0) {
    Write-Warning "Repo publikasi punya perubahan yang belum di-commit:"
    $dirty | ForEach-Object { Write-Host "  $_" }
    Write-Host ''
}

$published = @(Invoke-Git $PublicRepo @('ls-tree', '-r', '--name-only', 'HEAD')) | Where-Object { $_ -ne '' }
$devTracked = @(Invoke-Git $devRoot @('ls-files'))

$changed = New-Object System.Collections.Generic.List[string]
$missing = New-Object System.Collections.Generic.List[string]
$unreadable = New-Object System.Collections.Generic.List[string]
$same = 0

foreach ($rel in $published) {
    $rel = $rel -replace '/', [System.IO.Path]::DirectorySeparatorChar
    $devPath = Join-Path $devRoot $rel
    $pubPath = Join-Path $PublicRepo $rel
    if (-not (Test-Path -LiteralPath $devPath -PathType Leaf)) {
        $missing.Add($rel)
        continue
    }
    $hDev = Get-BlobHash $devRoot $devPath
    $hPub = Get-BlobHash $PublicRepo $pubPath
    if ($hDev -eq $hPub) { $same++; continue }

    $changed.Add($rel)
    if ($Apply) {
        $parent = Split-Path -Parent $pubPath
        if (-not (Test-Path -LiteralPath $parent)) {
            New-Item -ItemType Directory -Force -Path $parent | Out-Null
        }
        Copy-Item -LiteralPath $devPath -Destination $pubPath -Force
    }
}

$candidates = New-Object System.Collections.Generic.List[string]
foreach ($rel in $devTracked) {
    if ($published -contains $rel) { continue }
    if ($rel -match '^(tests|TorBoxMediaHub)/') { continue }
    if ($rel -match '\.md$') { continue }
    if ($rel -match '^(\.github|static|templates)/' -or $rel -match '\.py$' -or $rel -eq 'requirements.txt') {
        $candidates.Add($rel)
    }
}

Write-Host ("File publikasi : {0}" -f $published.Count)
Write-Host ("Sama           : {0}" -f $same)
Write-Host ("Berbeda        : {0}" -f $changed.Count)
Write-Host ("Hilang di dev  : {0}" -f $missing.Count)
Write-Host ''

if ($changed.Count -gt 0) {
    if ($Apply) {
        Write-Host 'Disalin:'
    } else {
        Write-Host 'Akan disalin (-Apply):'
    }
    $changed | ForEach-Object { Write-Host "  $_" }
    Write-Host ''
}

if ($missing.Count -gt 0) {
    Write-Host 'PERINGATAN: file ini ada di repo publikasi tetapi tidak ada di repo dev.'
    Write-Host 'Pindahkan dulu file-nya ke repo dev, atau hapus dari repo publikasi secara sadar.'
    $missing | ForEach-Object { Write-Host "  $_" }
    Write-Host ''
}

if ($candidates.Count -gt 0) {
    Write-Host 'Kandidat file publik baru (ada di dev, belum terlacak di publikasi):'
    $candidates | ForEach-Object { Write-Host "  $_" }
    Write-Host 'Tambahkan dengan `git add <file>` di repo publikasi bila memang untuk pengguna.'
    Write-Host ''
}

if ($missing.Count -gt 0) { exit 1 }

if ($changed.Count -eq 0) {
    Write-Host 'Tidak ada perbedaan: repo publikasi sudah sama dengan repo dev.'
    exit 0
}

if (-not $Apply) {
    Write-Host 'Jalankan ulang dengan -Apply untuk menyalin.'
    exit 0
}

Write-Host 'Langkah berikutnya di repo publikasi:'
Write-Host ("  git -C '{0}' status --short" -f $PublicRepo)
Write-Host ("  git -C '{0}' diff --stat" -f $PublicRepo)
Write-Host '  git add <file yang berubah>'
Write-Host '  git commit -m "<satu baris, tanpa detail pengembangan>"'
Write-Host '  git push origin main'
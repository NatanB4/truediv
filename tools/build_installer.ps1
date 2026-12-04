<#
.SYNOPSIS
  Builds the TrueDiv Windows installer (NSIS): Python engine (PyInstaller, one folder) plus Electron overlay.
.DESCRIPTION
  Output: overlay/release/TrueDiv-Setup-<version>.exe (and overlay/release/win-unpacked for testing without installing).
  Documentation: docs/instalador.md.
.PARAMETER ModelsDir
  Folder containing the prepared unique item models (mobilenetv2-features.onnx, unique_head.npz,
  unique_ensemble.npz, unique_ensemble_classes.json). Defaults to the tracked seed (seed/data/models).
.PARAMETER CatalogDir
  The data/cache/.cache folder with the downloaded artwork catalogs (bases, uniques, gems, official_money,
  extra_arts). Defaults to the tracked seed (seed/data/cache/.cache).
.PARAMETER Python
  Python 3.12+ verifies the seed and creates the build virtual environment. Defaults to the "py -3" launcher.
.PARAMETER SeedOnly
  Only verify inputs and assemble the seed in build/seed/data. No installation, network access, or Node.
#>
param(
  [string]$ModelsDir,
  [string]$CatalogDir,
  [string]$Python = 'py',
  [switch]$SeedOnly
)
$ErrorActionPreference = 'Stop'
$Root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$UsesRepoSeed = -not $ModelsDir -or -not $CatalogDir
if (-not $ModelsDir) { $ModelsDir = Join-Path $Root 'seed\data\models' }
if (-not $CatalogDir) { $CatalogDir = Join-Path $Root 'seed\data\cache\.cache' }

$Build = Join-Path $Root 'build'
$Seed = Join-Path $Build 'seed\data'
$PyEnv = Join-Path $Build 'pyenv'
$Overlay = Join-Path $Root 'overlay'
$MODELS = 'mobilenetv2-features.onnx', 'unique_head.npz', 'unique_ensemble.npz', 'unique_ensemble_classes.json'
# Artwork catalog to index filename mapping, also used by tools/packaging/repo_seed.py.
$CATALOGS = [ordered]@{
  bases = 'bases.json'; uniques = 'uniques.json'; gems = 'gem_index.json'
  official_money = 'static.json'; extra_arts = 'extra_arts.json'
}
# The seed contains only catalogs, icons, and models. Any other extension stops the build.
$SEED_EXTENSIONS = '.json', '.png', '.npz', '.onnx'
# Exclude secrets, SQLite databases and journals, logs, certificates, checkpoints, and
# local agent configuration from the entire package.
$FORBIDDEN_EXTENSIONS = '.db', '.db-wal', '.db-shm', '.db-journal', '.sqlite', '.sqlite3', '.jsonl', '.log',
  '.pt', '.pem', '.key', '.pfx', '.p12'
$FORBIDDEN_NAMES = '.env*', 'credentials*', '*token*', 'settings.local.json'

function Step($text) { Write-Host "`n== $text" -ForegroundColor Cyan }
function Check($ok, $text) { if (-not $ok) { throw $text } }
function Invoke-Native {
  param([string]$Exe, [string[]]$Arguments)
  & $Exe @Arguments
  if ($LASTEXITCODE -ne 0) { throw "$Exe $($Arguments -join ' ') falhou (código $LASTEXITCODE)." }
}

function Invoke-Python([string[]]$Arguments) {
  if ($Python -eq 'py') { Invoke-Native py (@('-3') + $Arguments) } else { Invoke-Native $Python $Arguments }
}
function Test-Filled($path) { (Test-Path -LiteralPath $path -PathType Leaf) -and (Get-Item -LiteralPath $path).Length -gt 2 }

Step 'Conferindo os insumos'
foreach ($name in $MODELS) {
  Check (Test-Filled (Join-Path $ModelsDir $name)) "Modelo ausente ou vazio: $ModelsDir\$name (passe -ModelsDir)."
}
foreach ($name in $CATALOGS.Keys) {
  $folder = Join-Path $CatalogDir $name
  Check (Test-Filled (Join-Path $folder $CATALOGS[$name])) "Índice do catálogo ausente ou vazio: $folder\$($CATALOGS[$name]) (passe -CatalogDir)."
  Check (Get-ChildItem -LiteralPath $folder -Recurse -File -Filter *.png | Select-Object -First 1) "Catálogo sem ícones: $folder (passe -CatalogDir)."
}
if ($UsesRepoSeed) { Invoke-Python @((Join-Path $Root 'tools\packaging\repo_seed.py'), 'check') }  # verify each seed file's hash
if (-not $SeedOnly) { Check (Get-Command node -ErrorAction SilentlyContinue) 'Node.js não encontrado.' }

Step 'Montando a semente (catálogo versionado + catálogos de arte + modelos)'
$SeedRoot = Join-Path $Build 'seed'
if (Test-Path $SeedRoot) { Remove-Item -LiteralPath $SeedRoot -Recurse -Force }
# Only catalog.json and the icons under data/cache come from Git. Artwork and models come from $CatalogDir and $ModelsDir.
$tracked = git -C $Root ls-files data/cache
Check ($LASTEXITCODE -eq 0 -and $tracked) 'git ls-files data/cache falhou.'
Check (-not (git -C $Root ls-files data/models data/cache/.cache)) 'data/models e data/cache/.cache não podem estar no git: a semente versionada fica em seed/.'
foreach ($rel in $tracked) {
  $target = Join-Path $Seed ($rel.Substring('data/'.Length))
  New-Item -ItemType Directory -Force (Split-Path $target) | Out-Null
  Copy-Item -LiteralPath (Join-Path $Root $rel) $target
}
$artSeed = Join-Path $Seed 'cache\.cache'
New-Item -ItemType Directory -Force $artSeed | Out-Null
foreach ($name in $CATALOGS.Keys) { Copy-Item -LiteralPath (Join-Path $CatalogDir $name) (Join-Path $artSeed $name) -Recurse }
$fixed = Join-Path $artSeed 'uniques\fixed'  # generated at runtime (only present when -CatalogDir points to a live data/ folder)
if (Test-Path -LiteralPath $fixed) { Remove-Item -LiteralPath $fixed -Recurse -Force }
New-Item -ItemType Directory -Force (Join-Path $Seed 'models') | Out-Null
foreach ($name in $MODELS) { Copy-Item -LiteralPath (Join-Path $ModelsDir $name) (Join-Path $Seed "models\$name") }
$strange = Get-ChildItem -Recurse -Force -File $Seed | Where-Object { $_.Extension.ToLower() -notin $SEED_EXTENSIONS }
Check (-not $strange) "Arquivos fora da lista permitida na semente: $($strange.FullName -join ', ')"
$seedFiles = Get-ChildItem -Recurse -Force -File $Seed | Measure-Object Length -Sum
Write-Host ('Semente: {0} arquivos, {1:N1} MB em {2}' -f $seedFiles.Count, ($seedFiles.Sum / 1MB), $Seed)
if ($SeedOnly) { return }

Step 'Venv de build (só as dependências do motor)'
if (-not (Test-Path (Join-Path $PyEnv 'Scripts\python.exe'))) {
  Invoke-Python @('-m', 'venv', $PyEnv)
}
$Py = Join-Path $PyEnv 'Scripts\python.exe'
Invoke-Native $Py @('-c', 'import sys; assert sys.version_info >= (3, 12), sys.version')
Invoke-Native $Py @('-m', 'pip', 'install', '--disable-pip-version-check', '-q', '-r', (Join-Path $Root 'tools\packaging\requirements-engine.txt'))

Step 'Coletando os avisos do motor e o código-fonte do FFmpeg para a release'
$ffmpegSourceRelative = Invoke-Native $Py @((Join-Path $Root 'tools\packaging\collect_licenses.py'))
$ffmpegSource = Join-Path $Root $ffmpegSourceRelative

Step 'Motor (PyInstaller, uma pasta)'
Invoke-Native $Py @('-m', 'PyInstaller', '--noconfirm', '--clean', '--log-level', 'WARN',
  '--distpath', (Join-Path $Build 'engine'), '--workpath', (Join-Path $Build 'pyinstaller'),
  (Join-Path $Root 'tools\packaging\truediv-engine.spec'))
$EngineExe = Join-Path $Build 'engine\truediv-engine\truediv-engine.exe'
$ErrorActionPreference = 'Continue'  # running without arguments intentionally writes to stderr
& $EngineExe 2>&1 | Out-Null
$ErrorActionPreference = 'Stop'
Check ($LASTEXITCODE -eq 2) "O motor empacotado não respondeu ao uso sem argumentos (código $LASTEXITCODE)."

Step 'Overlay (vite + electron-builder, NSIS)'
Push-Location $Overlay
try {
  Invoke-Native npm @('ci', '--no-audit', '--no-fund')
  Invoke-Native npm @('run', 'dist')
} finally { Pop-Location }

Step 'Conferindo que nenhum segredo ou dado local entrou no pacote'
$unpacked = Join-Path $Overlay 'release\win-unpacked'
$bad = Get-ChildItem -Recurse -Force -File $unpacked | Where-Object {
  $file = $_
  $file.Extension.ToLower() -in $FORBIDDEN_EXTENSIONS -or ($FORBIDDEN_NAMES | Where-Object { $file.Name -like $_ })
}
Check (-not $bad) "Arquivos proibidos no pacote: $($bad.FullName -join ', ')"

$installer = Get-ChildItem (Join-Path $Overlay 'release') -Filter 'TrueDiv-Setup-*.exe' | Sort-Object LastWriteTime | Select-Object -Last 1
Check $installer 'Instalador não encontrado em overlay/release.'
$size = '{0:N0} MB' -f ($installer.Length / 1MB)
$unpackedSize = '{0:N0} MB' -f ((Get-ChildItem -Recurse -File $unpacked | Measure-Object Length -Sum).Sum / 1MB)
Write-Host "`nInstalador: $($installer.FullName) ($size; instalado: $unpackedSize)" -ForegroundColor Green
Write-Host "Código-fonte do FFmpeg (LGPL-2.1): $ffmpegSource"
Write-Host 'Anexe o arquivo-fonte à release do GitHub junto do instalador.'

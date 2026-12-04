# Bundle the TrueDiv engine in a single PyInstaller folder for fast startup. Run tools/build_installer.ps1,
# which prepares the seed (catalog, icons, and models) under build/seed/data before this step.
from pathlib import Path
import sys

ROOT = Path(SPECPATH).resolve().parents[1]
SEED = ROOT / "build" / "seed" / "data"
if not (SEED / "cache" / "catalog.json").is_file():
    raise SystemExit(f"Semente ausente em {SEED}: rode tools/build_installer.ps1")

# seed_sync.py reads the seed manifest at startup. It contains the size and SHA-256 of each file in cache/ and models/.
sys.path.insert(0, str(ROOT / "tools" / "packaging"))
import seed_sync  # noqa: E402

MANIFEST = SEED.parent / seed_sync.MANIFEST_NAME
seed_sync.write_manifest(SEED, MANIFEST)

# Resources loaded relative to Path(__file__): package JSON files and digit exemplars.
datas = [(str(path), "truediv") for path in (ROOT / "truediv").glob("*.json")]
datas += [(str(ROOT / "data" / "digits"), "data/digits"), (str(SEED), "seed/data"),
          (str(ROOT / "overlay" / "package.json"), "overlay"),
          (str(MANIFEST), "seed")]

# Exclude preparation and training dependencies and test and server tools from the runtime package.
EXCLUDES = ["torch", "torchvision", "onnx", "pytest", "tkinter", "matplotlib", "scipy", "pandas", "IPython",
            "waitress", "truediv.price_server"]

a = Analysis(
    [str(ROOT / "tools" / "packaging" / "engine_entry.py")],
    pathex=[str(ROOT), str(ROOT / "tools" / "packaging")],
    datas=datas,
    hiddenimports=["truediv.engine", "truediv.demo"],
    excludes=EXCLUDES,
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="truediv-engine",
    console=True,  # Electron pipes stdin/stdout and hides the window (windowsHide).
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="truediv-engine", upx=False)

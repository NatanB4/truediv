# PyInstaller: motor do TrueDiv em uma pasta (one-folder, abre rápido). Rode pelo tools/build_installer.ps1,
# que prepara a semente em build/seed/data (catálogo, ícones e modelos) antes desta etapa.
from pathlib import Path
import sys

ROOT = Path(SPECPATH).resolve().parents[1]
SEED = ROOT / "build" / "seed" / "data"
if not (SEED / "cache" / "catalog.json").is_file():
    raise SystemExit(f"Semente ausente em {SEED}: rode tools/build_installer.ps1")

# Manifesto da semente (tamanho e sha256 de cada arquivo de cache/ e models/), lido na abertura por seed_sync.py.
sys.path.insert(0, str(ROOT / "tools" / "packaging"))
import seed_sync  # noqa: E402

MANIFEST = SEED.parent / seed_sync.MANIFEST_NAME
seed_sync.write_manifest(SEED, MANIFEST)

# Recursos lidos ao lado do código (Path(__file__)): os JSON do pacote e os exemplos dos dígitos.
datas = [(str(path), "truediv") for path in (ROOT / "truediv").glob("*.json")]
datas += [(str(ROOT / "data" / "digits"), "data/digits"), (str(SEED), "seed/data"),
          (str(ROOT / "overlay" / "package.json"), "overlay"),
          (str(MANIFEST), "seed")]

# Só preparo e treino (nunca em tempo de uso) e ferramentas de teste/servidor: fora do pacote.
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
    console=True,  # stdin/stdout em pipe com o Electron; a janela fica escondida (windowsHide)
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="truediv-engine", upx=False)

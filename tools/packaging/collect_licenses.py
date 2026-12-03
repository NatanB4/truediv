"""Copia os avisos integrais do Python e dos wheels usados pelo PyInstaller."""

import json
import sys
from hashlib import file_digest
from http.client import HTTPException
from importlib.metadata import Distribution, distribution
from pathlib import Path, PurePosixPath
from shutil import copyfile, copyfileobj, rmtree
from tempfile import TemporaryDirectory
from urllib.error import URLError
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / "build" / "licenses" / "engine"
MANIFEST = ROOT / "overlay" / "installer" / "engine-licenses.json"
RELEASE_EXTRA = ROOT / "build" / "release-extra"
FFMPEG_SOURCE_COMMIT = "7e0f58e459a06b8a9ae6247923d619d24582fe79"
FFMPEG_SOURCE_NAME = f"opencv_3rdparty-{FFMPEG_SOURCE_COMMIT}.tar.gz"
FFMPEG_SOURCE_URL = f"https://github.com/opencv/opencv_3rdparty/archive/{FFMPEG_SOURCE_COMMIT}.tar.gz"
# Fixar o SHA-256 dos bytes do tar.gz publicado no URL acima antes da primeira release.
FFMPEG_SOURCE_SHA256: str | None = "6a68f12dd53a63aaaa7fb1920d0914f8a21498f0fcfc1ff85bfa3885ef927494"


def wheel_license(wheel: Distribution, relative: str) -> Path:
    """Localiza um texto na dist-info do próprio wheel, pelo RECORD."""
    suffix = PurePosixPath(relative).parts
    for entry in wheel.files or ():
        if entry.parts[0].endswith(".dist-info") and entry.parts[1:] == suffix:
            return Path(wheel.locate_file(entry))
    raise FileNotFoundError(f"{wheel.name} {wheel.version}: falta {relative} na dist-info")


def license_source(entry: dict[str, str]) -> Path:
    if "wheel" not in entry:
        return Path(sys.base_prefix) / entry["path"]
    wheel = distribution(entry["wheel"])
    if "distInfo" in entry:
        return wheel_license(wheel, entry["distInfo"])
    return Path(wheel.locate_file(entry["path"]))


def collect_engine_licenses() -> None:
    # O aviso versionado identifica a fonte desta DLL Windows x64.
    ffmpeg = distribution("opencv-python").locate_file("cv2/opencv_videoio_ffmpeg510_64.dll")
    with ffmpeg.open("rb") as binary:
        if file_digest(binary, "sha256").hexdigest() != "939bb62c07dd6884fef14d31bd423aee1be8f6a08cac599593b73540b8e3c326":
            raise ValueError("A DLL do FFmpeg mudou. Confira a fonte correspondente e atualize o NOTICE.txt.")

    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    sources = {name: license_source(entry) for name, entry in manifest.items()}
    for source in sources.values():
        if not source.is_file() or source.stat().st_size == 0:
            raise FileNotFoundError(f"Texto de licença ausente ou vazio: {source}")
    if OUTPUT.resolve() != OUTPUT:
        raise ValueError(f"A pasta de avisos do motor aponta para fora do caminho esperado: {OUTPUT}")
    if OUTPUT.exists():
        rmtree(OUTPUT)
    for name, source in sources.items():
        target = OUTPUT / name
        target.parent.mkdir(parents=True, exist_ok=True)
        copyfile(source, target)


def download_ffmpeg_source() -> Path:
    RELEASE_EXTRA.mkdir(parents=True, exist_ok=True)
    target = RELEASE_EXTRA / FFMPEG_SOURCE_NAME
    try:
        with target.open("rb") as source:
            if file_digest(source, "sha256").hexdigest() == FFMPEG_SOURCE_SHA256:
                return target
    except FileNotFoundError:
        pass

    with TemporaryDirectory(prefix=".ffmpeg-", dir=RELEASE_EXTRA) as temp:
        archive = Path(temp) / FFMPEG_SOURCE_NAME
        try:
            with urlopen(FFMPEG_SOURCE_URL, timeout=30) as response, archive.open("wb") as output:
                copyfileobj(response, output, length=1024 * 1024)
        except (URLError, TimeoutError, ConnectionError, HTTPException) as error:
            raise RuntimeError(f"Falha ao baixar o código-fonte do FFmpeg. Verifique o acesso ao GitHub: {error}") from error

        with archive.open("rb") as source:
            digest = file_digest(source, "sha256").hexdigest()
        if FFMPEG_SOURCE_SHA256 is None:
            raise ValueError(f"Falta fixar o SHA-256 do arquivo-fonte do FFmpeg em collect_licenses.py. Recebido: {digest}.")
        if digest != FFMPEG_SOURCE_SHA256:
            raise ValueError(f"SHA-256 divergente para {FFMPEG_SOURCE_NAME}: recebido {digest}.")
        archive.replace(target)
    return target


if __name__ == "__main__":
    try:
        collect_engine_licenses()
        archive = download_ffmpeg_source()
    except (OSError, RuntimeError, ValueError) as error:
        raise SystemExit(str(error)) from error
    print(archive.relative_to(ROOT).as_posix())

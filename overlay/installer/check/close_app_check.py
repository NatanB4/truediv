"""Check the close-app.nsh functions against dummy processes: nothing is installed and no window opens.

Compile `harness.nsi` (functions only) and `dummy.cs` in a temporary directory, with the NSIS electron-builder already downloaded.
Windows only: python overlay/installer/check/close_app_check.py [directory containing .nsh files [parts]]
"""
import ctypes
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

ctypes.windll.kernel32.SetErrorMode(0x0001 | 0x0002 | 0x8000)
FLAGS = 0x08000000 | 0x00004000  # CREATE_NO_WINDOW | BELOW_NORMAL_PRIORITY_CLASS
HERE = Path(__file__).resolve().parent
SOURCE = (Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else HERE.parent) / "close-app.nsh"
WORK = Path(tempfile.mkdtemp(prefix="truediv-nsis-"))
MAKENSIS = next(Path(os.environ["LOCALAPPDATA"], "electron-builder/Cache/nsis-3.0.4.1").glob("*/Bin/makensis.exe"))
CSC = r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
failures: list[str] = []
dummy, harness = WORK / "dummy.exe", WORK / "harness.exe"
subprocess.run([CSC, "/nologo", "/target:winexe", f"/out:{dummy}", str(HERE / "dummy.cs")], check=True, creationflags=FLAGS)
built = subprocess.run([str(MAKENSIS), "-INPUTCHARSET", "UTF8", f"-DOUT={harness}", f"-DSOURCE={SOURCE}", str(HERE / "harness.nsi")],
                       capture_output=True, creationflags=FLAGS)
assert built.returncode == 0, built.stdout.decode("utf-8", "replace")[-1500:]
started: list[subprocess.Popen] = []


def install(name):
    folder = WORK / name
    (folder / "resources" / "engine").mkdir(parents=True, exist_ok=True)
    for target in (folder / "TrueDiv.exe", folder / "resources" / "engine" / "truediv-engine.exe"):
        shutil.copy2(dummy, target)
    clean = folder / "resources" / "engine" / "limpo.txt"
    clean.unlink(missing_ok=True)
    return folder, clean


def start(exe, *args):
    proc = subprocess.Popen([str(exe), *args], creationflags=FLAGS, stdin=subprocess.PIPE)
    started.append(proc)
    time.sleep(1.2)
    return proc


def run(folder, close=True, appdata=None, path=""):
    out = WORK / "saida.txt"
    out.unlink(missing_ok=True)
    env = {**os.environ, "TD_DIR": str(folder), "TD_OUT": str(out), "TD_CLOSE": "1" if close else "0", "TD_PATH": path}
    if appdata:
        env["APPDATA"] = str(appdata)
    cwd = folder if Path(folder).is_dir() else WORK  # the process's working directory does not change the result
    subprocess.run([str(harness), "/S"], env=env, timeout=600, creationflags=FLAGS, check=True, cwd=cwd)
    return dict(line.split("=") for line in out.read_text().split())


def short(path):
    buffer = ctypes.create_unicode_buffer(600)
    ctypes.windll.kernel32.GetShortPathNameW(str(path), buffer, 600)
    return buffer.value


def show(name, ok, detail=""):
    print(f"{'ok    ' if ok else 'FALHOU'} {name} {detail}", flush=True)
    if not ok:
        failures.append(name)


def caminhos():
    # Paths: whether fully qualified, the full path, and the parent. Non-fully-qualified paths never resolve against the process's working directory.
    for text, *expected in (("C:", "1", "C:", "C:"), ("C:\\x", "1", "C:\\x", "C:"), ("C:\\x\\..\\y\\", "1", "C:\\y", "C:\\x\\..\\y"), ("C:\\x\\y", "1", "C:\\x\\y", "C:\\x"),
                            ("C:x", "0", "C:x", "C:x"), ("x\\y", "0", "x\\y", "x"), ("x", "0", "x", "x"), ("\\\\s\\p", "1", "\\\\s\\p", "\\\\s\\p"),
                            ("\\\\s\\p\\x", "1", "\\\\s\\p\\x", "\\\\s\\p"), ("\\\\s", "1", "\\\\s", "\\\\s"), ("\\\\.\\C:\\x", "0", "\\\\.\\C:\\x", "\\\\.\\C:"),
                            ("\\\\?\\C:\\x\\y", "1", "C:\\x\\y", "\\\\?\\C:\\x"), ("\\\\?\\UNC\\s\\p\\x", "1", "\\\\s\\p\\x", "\\\\?\\UNC\\s\\p")):
        r = run(WORK, close=False, path=text)
        show(f"caminho {text}", [r["completo"], r["inteiro"], r["cima"]] == expected, r)
    (WORK / "existe").mkdir()
    for text in ("existe", "existe\\x"):
        show(f"{text}, a partir da pasta atual, não vira identidade", run(WORK, close=False, path=text)["chave"] == text)


def fechar():
    folder, clean = install("nada aberto")
    r = run(folder)
    show("nada aberto: nem espera", r["antes"] == "0" and r["depois"] == "0" and int(r["ms"]) < 14000, r)  # the request timeout is 15 s: it did not wait

    folder, clean = install("educado")
    app = start(folder / "TrueDiv.exe")
    r = run(folder)
    show("app e motor fecham com o pedido; o motor grava", r["antes"] == "2" and r["depois"] == "0" and clean.exists() and app.poll() == 0, r)

    folder, clean = install("lento")
    app = start(folder / "TrueDiv.exe", "lento")
    r = run(folder)
    show("app que demora 8 s para sair (o motor gravando) é esperado, não encerrado", r["depois"] == "0" and app.poll() == 0, r)

    folder, clean = install("teimoso")
    app = start(folder / "TrueDiv.exe", "teimoso")
    r = run(folder)
    show("app que ignora o pedido é encerrado, e o motor com ele", r["depois"] == "0" and app.poll() == 1, r)

    folder, clean = install("presos")
    app = start(folder / "TrueDiv.exe", "teimoso", "preso")
    r = run(folder)
    show("app e motor presos são encerrados", r["antes"] == "2" and r["depois"] == "0" and not clean.exists(), r)

    folder, clean = install("orfao")
    engine = start(folder / "resources" / "engine" / "truediv-engine.exe", "preso")
    r = run(folder)
    show("motor órfão, sem o app, é encerrado", r["antes"] == "1" and r["depois"] == "0" and engine.poll() is not None, r)

    mine, _ = install("TrueDiv")
    sibling, _ = install("TrueDiv2")
    other, _ = install("outra/TrueDiv")
    keep = [start(sibling / "TrueDiv.exe", "so"), start(other / "TrueDiv.exe", "so")]
    app = start(mine / "TrueDiv.exe")
    r = run(mine)
    show("outra instalação e a pasta vizinha (TrueDiv2) não são tocadas", r["antes"] == "2" and r["depois"] == "0" and all(p.poll() is None for p in keep), r)

    folder, clean = install("João D'Ávila & cia/True Div")
    app = start(folder / "TrueDiv.exe")
    r = run(folder)
    show("acento, espaço, apóstrofo e &", r["antes"] == "2" and r["depois"] == "0" and clean.exists(), r)

    folder, clean = install("nome comprido para o formato curto/TrueDiv")
    app = start(folder / "TrueDiv.exe")
    r = run(short(folder))
    show(f"pasta no formato curto ({short(folder)[-30:]})", r["antes"] == "2" and r["depois"] == "0" and clean.exists(), r)

    folder, clean = install("CAIXA")
    app = start(folder / "TrueDiv.exe")
    r = run(str(folder).upper())
    show("maiúsculas e minúsculas", r["antes"] == "2" and r["depois"] == "0", r)


def dados():
    roaming = WORK / "Roaming"
    (roaming / "TrueDiv").mkdir(parents=True, exist_ok=True)
    cases = [(roaming / "TrueDiv", "1"), (roaming / "truediv", "1"), (roaming / "TrueDiv" / "data", "1"), (roaming, "1"), (WORK, "1"),
             (roaming / "TrueDiv2", "0"), (roaming / "Outro" / "TrueDiv", "0"), (WORK / "Programs" / "TrueDiv", "0")]
    for path, expected in cases:
        r = run(path, close=False, appdata=roaming)
        show(f"pasta dos dados: {path.relative_to(WORK.parent)}", r["dados"] == expected, r["dados"])

    # The same place written differently: 8.3, trailing slash, .., /, UNC, \\?\ prefix, and junction.
    player = WORK / "Roaming comprido do jogador"
    (player / "TrueDiv" / "data").mkdir(parents=True)
    unc = "\\\\localhost\\" + str(player / "TrueDiv").replace(":", "$", 1)
    link, deep = WORK / "atalho", WORK / "atalho fundo"
    subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(player / "TrueDiv")], check=True, capture_output=True, creationflags=FLAGS)
    subprocess.run(["cmd", "/c", "mklink", "/J", str(deep), str(player / "TrueDiv" / "data")], check=True, capture_output=True, creationflags=FLAGS)
    ways = {"formato curto": Path(short(player)) / "TrueDiv", "formato curto, subpasta que não existe": Path(short(player)) / "TrueDiv" / "nova" / "mais",
            "barra no fim": f"{player / 'TrueDiv'}\\", "com ..": f"{player}\\x\\..\\TrueDiv", "barra normal": (player / "TrueDiv").as_posix(),
            "prefixo": f"\\\\?\\{player / 'TrueDiv'}", "maiúsculas": str(player / "TrueDiv").upper(), "junção": link, "dentro da junção": link / "x" / "y",
            "junção para dentro dos dados": deep / "x", "a pasta de cima, curta": short(player), "o disco": f"{player.drive}\\"}
    if Path(unc).exists():  # administrative share: only available to administrators
        ways |= {"UNC": unc, "UNC, subpasta que não existe": f"{unc}\\nova", "UNC com prefixo": "\\\\?\\UNC" + unc[1:]}
    else:
        print("pulado UNC (sem o compartilhamento administrativo)")
    for name, path in ways.items():
        show(f"a pasta dos dados escrita de outro jeito: {name}", run(path, close=False, appdata=player)["dados"] == "1", str(path)[-50:])
    show("APPDATA no formato curto, pasta comprida", run(player / "TrueDiv", close=False, appdata=short(player))["dados"] == "1")
    profile = WORK / "perfil por junção"
    subprocess.run(["cmd", "/c", "mklink", "/J", str(profile), str(player)], check=True, capture_output=True, creationflags=FLAGS)
    show("APPDATA por junção", run(player / "TrueDiv" / "nova", close=False, appdata=profile)["dados"] == "1")
    profile.rmdir()
    absent = WORK / "perfil novo"
    absent.mkdir()
    for name, path in {"igual": absent / "TrueDiv", "subpasta": absent / "TrueDiv" / "a", "com ..": f"{absent}\\y\\..\\truediv"}.items():
        show(f"dados que ainda não existem: {name}", run(path, close=False, appdata=absent)["dados"] == "1")
    for name, path in {"vizinha": player / "TrueDiv2", "prefixo do nome": player / "True", "outro disco que não existe": "Q:\\TrueDiv",
                       "servidor que não existe": "\\\\servidor.invalid\\p\\TrueDiv", "irmã": WORK / "Programs" / "TrueDiv",
                       "irmã que não existe, dados que não existem": absent / "Outro"}.items():
        show(f"não é a dos dados: {name}", run(path, close=False, appdata=player if "dados" not in name else absent)["dados"] == "0")
    link.rmdir()
    deep.rmdir()


def juncao():
    folder, clean = install("fechar pela junção")
    link = WORK / "atalho do programa"
    subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(folder)], check=True, capture_output=True, creationflags=FLAGS)
    app = start(folder / "TrueDiv.exe")
    r = run(link)
    show("fecha o app mesmo com a pasta escrita pela junção", r["antes"] == "2" and r["depois"] == "0" and clean.exists(), r)
    link.rmdir()


def conteudo():
    clone = WORK / "clone"
    clone.mkdir(exist_ok=True)
    for setup, expected in (([], "0"), (["README.md"], "1")):
        for name in setup:
            (clone / name).write_text("x")
        r = run(clone, close=False)
        show(f"pasta com {setup or 'nada'}", r["outros"] == expected, r["outros"])
    leftover = WORK / "sobras"
    (leftover / "resources").mkdir(parents=True, exist_ok=True)
    (leftover / "locales").mkdir(exist_ok=True)
    show("sobras de uma instalação que falhou", run(leftover, close=False)["outros"] == "0")
    folder, _ = install("instalado")
    show("já instalado ali (atualização)", run(folder, close=False)["outros"] == "0")
    (folder / "README.md").write_text("x")
    show("já instalado ali, com um arquivo do jogador", run(folder, close=False)["outros"] == "1")
    show("pasta que não existe", run(WORK / "nova", close=False)["outros"] == "0")


try:
    for part in (caminhos, fechar, dados, juncao, conteudo):
        if len(sys.argv) < 3 or part.__name__ in sys.argv[2:]:
            part()
finally:
    for proc in started:
        if proc.poll() is None:
            proc.kill()
    time.sleep(1)
    shutil.rmtree(WORK, ignore_errors=True)  # the temporary directory created by this script
raise SystemExit(1 if failures else 0)

"""Verify that no installer or uninstaller path deletes anything it did not put there: the real installer.nsh, with the
electron-builder section and uninstaller on both sides, and environment variables replacing the registry. Nothing is installed, no window
opens, and only a temporary directory is touched.

Windows only, after `npm ci`: python overlay/installer/check/folder_check.py [directory containing .nsh files [parts]]
"""
import ctypes
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ctypes.windll.kernel32.SetErrorMode(0x0001 | 0x0002 | 0x8000)
FLAGS = 0x08000000 | 0x00004000  # CREATE_NO_WINDOW | BELOW_NORMAL_PRIORITY_CLASS
HERE = Path(__file__).resolve().parent
SOURCES = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else HERE.parent
TEMPLATES = HERE.parents[1] / "node_modules/app-builder-lib/templates/nsis"
MAKENSIS = next(Path(os.environ["LOCALAPPDATA"], "electron-builder/Cache/nsis-3.0.4.1").glob("*/Bin/makensis.exe"))
WORK = Path(tempfile.mkdtemp(prefix="truediv-nsis-"))
BUILD, ROOT = WORK / "build", WORK / "raiz"
failures: list[str] = []


def read(path):
    return path.read_text(encoding="utf-8-sig").replace("\r\n", "\n")


def piece(text, start, end):
    a = text.index(start)
    return text[a:text.index(end, a)]


def compile_side(out, sources, *defines):
    built = subprocess.run([str(MAKENSIS), "-INPUTCHARSET", "UTF8", "-V2", f"-DOUT={out}", f"-DSOURCES={sources}", f"-DTEMPLATE={BUILD}", *defines,
                            str(HERE / "flow.nsi")], capture_output=True, creationflags=FLAGS)
    assert built.returncode == 0, (built.stdout + built.stderr).decode("utf-8", "replace")[-2500:]


def prepare():
    BUILD.mkdir(parents=True)
    (BUILD / "velho").mkdir()
    util = read(TEMPLATES / "include/installUtil.nsh")
    registry = piece(util, "!macro readReg", "!macroend")
    util = util.replace(registry, """!macro readReg VAR ROOT_KEY SUB_KEY NAME
  ${If} $installMode == "all"
  ${AndIf} "${ROOT_KEY}" == "SHELL_CONTEXT"
    ReadEnvStr "${VAR}" "TD_HKLM_${NAME}"
  ${Else}
    ReadEnvStr "${VAR}" "TD_HKCU_${NAME}"
  ${EndIf}
""").replace("${StdUtils.GetParentPath} $R5 `${TO}`", "${GetParent} `${TO}` $R5").replace("Sleep 1000", "Sleep 10")
    remove = read(TEMPLATES / "uninstaller.nsh")
    parts = {"installUtil.nsh": util, "remove-functions.nsh": piece(remove, "Function un.atomicRMDir", "!ifndef UNINSTALL_SECTION_NAME"),
             "remove.nsh": piece(remove, "    ${if} ${isUpdated}\n      CreateDirectory", "RMDir /r $INSTDIR") + "RMDir /r $INSTDIR\n",
             # the installer.nsh from an old build checks nothing
             "velho/installer.nsh": "!macro customCheckAppRunning\n!macroend\n!macro customUnInstall\n!macroend\n"}
    for name, text in parts.items():
        (BUILD / name).write_text(text, encoding="utf-8-sig")
    compile_side(BUILD / "flow.exe", SOURCES)
    for name, sources in (("novo", SOURCES), ("velho", BUILD / "velho")):
        compile_side(BUILD / f"{name}-passada.exe", sources, "-DBUILD_UNINSTALLER", f"-DUNOUT={BUILD / f'un-{name}.exe'}")
        subprocess.run([str(BUILD / f"{name}-passada.exe"), "/S"], check=True, creationflags=FLAGS, timeout=600)


APP = ["TrueDiv.exe", "chrome_100_percent.pak", "ffmpeg.dll", "icudtl.dat", "resources/app.asar", "resources/engine/truediv-engine.exe",
       "resources/engine/_internal/base_library.zip", "resources/engine/_internal/numpy/x.pyd", "resources/licenses/THIRD_PARTY.md", "locales/pt-BR.pak"]
DATA = ["data/truediv.db", "data/captures/a.png", "window.json"]
CLONE = ["README.md", ".git/HEAD", "truediv/engine.py"]


def fill(folder, names):
    for name in names:
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x")
    return folder


def listed(folder, names=APP):
    """The list the build adds to the package (check-package.cjs)."""
    lines = "\r\n" + "".join(name.replace("/", "\\") + "\r\n" for name in names) + "*\r\n"
    (folder / "resources" / "files.txt").write_bytes(lines.encode("utf-16-le"))
    return folder


def tree(folder):
    return sorted(str(path.relative_to(folder)) for path in folder.rglob("*") if path.is_file()) if folder.exists() else None


def call(args, env, cwd):
    clean = {key: value for key, value in os.environ.items() if not key.startswith("TD_")}
    full = {**clean, "TD_ROOT": str(ROOT), "LOCALAPPDATA": str(ROOT / "Local"), "APPDATA": str(ROOT / "Sem dados"), **{k: str(v) for k, v in env.items()}}
    return subprocess.run(args, env=full, cwd=cwd or BUILD, creationflags=FLAGS, timeout=900).returncode


def registered(root, folder, old="novo", location=True):
    """An installation registered at `folder`, with its uninstaller."""
    shutil.copy2(BUILD / f"un-{old}.exe", folder / "Uninstall TrueDiv.exe")
    env = {f"TD_{root}_UninstallString": f'"{folder / "Uninstall TrueDiv.exe"}" /currentuser'}
    return env | ({f"TD_{root}_InstallLocation": location if isinstance(location, str) else folder} if location else {})


def install(folder, cwd=None, args=(), **env):
    out = WORK / "saida.txt"
    out.unlink(missing_ok=True)
    code = call([str(BUILD / "flow.exe"), "/S", *args], {"TD_DIR": folder, "TD_OUT": out, **env}, cwd)
    return code, out.read_bytes().decode("utf-16-le") if out.exists() else None


def uninstall(folder, cwd=None, old="novo", args="", **env):
    runner = WORK / "old-uninstaller.exe"
    shutil.copy2(BUILD / f"un-{old}.exe", runner)
    return call(f'"{runner}" /S /KEEP_APP_DATA /currentuser {args} _?={folder}', env, cwd)


def show(name, ok, detail=""):
    print(f"{'ok    ' if ok else 'FALHOU'} {name} {'' if ok else detail}", flush=True)
    if not ok:
        failures.append(name)


def trying(folder, **env):
    return lambda: install(folder, **env)


def refused(name, code, keep, action):
    """`action` exits with `code` and leaves everything in `keep` untouched."""
    before = tree(keep)
    got = action()
    got = got[0] if isinstance(got, tuple) else got
    show(name, got == code and tree(keep) == before, f"saiu com {got}; antes {before}; depois {tree(keep)}")


def normal():
    """A normal installation can still update and uninstall."""
    for label, data in (("com dados", True), ("sem a pasta dos dados", False)):
        for updated in ("1", "0"):
            for cwd in (None, "C:\\"):
                base = ROOT / f"normal-{label}-{updated}-{bool(cwd)}"
                program = listed(fill(base / "Local" / "Programs" / "truediv", APP))
                if data:
                    fill(base / "Roaming" / "TrueDiv", DATA)
                shutil.copy2(BUILD / "un-novo.exe", program / "Uninstall TrueDiv.exe")
                code = uninstall(program, cwd=cwd, APPDATA=base / "Roaming", TD_FLAG_isUpdated=updated)
                show(f"desinstalador, instalação normal, {label}, atualização={updated}, pasta atual={cwd or 'a da prova'}: sai inteira e os dados ficam",
                     code == 0 and not tree(program) and (tree(base / "Roaming") == sorted(str(Path("TrueDiv", n)) for n in DATA) if data else True),
                     f"código {code}, sobrou {tree(program)}")
    for old in ("novo", "velho"):
        base = ROOT / f"atualiza-{old}"
        program, roaming = fill(base / "Programs" / "truediv", APP), fill(base / "Roaming" / "TrueDiv", DATA).parent
        fill(program, ["desktop.ini", "Thumbs.db", "debug.log", "resources/elevate.exe", "uninstallerIcon.ico", "resources/engine/_internal/Thumbs.db"])
        before = tree(roaming)
        code, out = install(program, APPDATA=roaming, TD_FLAG_isUpdated="1", **registered("HKCU", program, old))
        show(f"atualização no mesmo lugar, desinstalador {old}: os dados ficam", code == 0 and out == f"{program}|{program}\\TrueDiv.exe"
             and tree(program) == ["TrueDiv.exe"] and tree(roaming) == before, f"{code} {out} {tree(program)}")


def registrada():
    """The registered version is somewhere it cannot be deleted."""
    for old in ("novo", "velho"):
        base = ROOT / f"nos-dados-{old}"
        roaming = fill(base / "Roaming" / "TrueDiv", APP + DATA)
        env = {"APPDATA": roaming.parent, **registered("HKCU", roaming, old)}
        refused(f"instalada dentro da pasta dos dados, o jogador escolhe outra ({old})", 6, roaming, trying(base / "Jogos" / "TrueDiv", **env))
        refused(f"instalada dentro da pasta dos dados, no mesmo lugar ({old})", 4, roaming, trying(roaming, **env))
        clone = fill(ROOT / f"clone-{old}" / "truediv", APP + CLONE)
        env = registered("HKCU", clone, old)
        refused(f"instalada dentro do clone, no mesmo lugar ({old})", 6, clone, trying(clone, **env))
        refused(f"instalada dentro do clone, o jogador escolhe outra ({old})", 6, clone, trying(clone.parent / "Jogos" / "TrueDiv", **env))


def extras():
    """One extra file in each location."""
    for name, extra in {"banco perdido na raiz": "truediv.db", "banco no motor": "resources/engine/data/truediv.db", "captura": "captures/a.png",
                        "anotação do jogador": "notas.txt", "banco no fundo": "resources/engine/_internal/data/truediv.db",
                        "o -wal do banco": "resources/engine/_internal/a.db-wal", "o -shm": "resources/engine/_internal/a.db-shm",
                        "outro banco": "resources/engine/_internal/cache.db", "banco de lado": "resources/engine/_internal/truediv.db.corrupt-1",
                        "log do jogo": "resources/licenses/Client.txt", "ajustes": "resources/licenses/window.json",
                        "dll numa pasta": "extras/x.dll", "pasta com nome de dll": "x.dll/a", "em locales": "locales/a.txt", "em resources": "resources/a.txt", "em engine": "resources/engine/a.txt",
                        "pasta em engine": "resources/engine/data/a.png"}.items():
        folder = fill(ROOT / f"extra-{name}", [*APP, extra])
        refused(f"registrada, sem lista, com {name}", 6, folder, trying(ROOT / "outro" / "TrueDiv", **registered("HKCU", folder, "velho")))
        refused(f"desinstalador: {name}", 6, folder, lambda: uninstall(folder))
    folder = listed(fill(ROOT / "extra-lista", [*APP, "resources/engine/_internal/numpy/captura.png"]))
    refused("com a lista, um arquivo a mais no fundo", 6, folder, lambda: uninstall(folder, TD_FLAG_isUpdated="1"))
    folder = listed(fill(ROOT / "extra-lista-2", [*APP, "resources/engine/_internal/numpy/x.py"]))
    refused("com a lista, um nome que é pedaço de outro", 6, folder, trying(ROOT / "outro" / "TrueDiv", **registered("HKCU", folder, "velho")))

    # .dll and .pak files the installer did not add, at the root and in locales, with the list present.
    for name in ("plugin-do-jogador.dll", "minha.pak", "locales/minha.pak", "locales/plugin.dll"):
        folder = listed(fill(ROOT / f"extensao-{name.replace('/', '-')}", [*APP, name]))
        refused(f"com a lista, {name}: desinstalador", 6, folder, lambda: uninstall(folder))
        refused(f"com a lista, {name}: atualização", 6, folder, trying(ROOT / "outro" / "TrueDiv", **registered("HKCU", folder, "velho")))
    for name, mods in {"dll": ["mod.dll", "outro.dll"], "pak": ["textura.pak", "som.pak"]}.items():
        folder = fill(ROOT / f"mods-{name}" / "truediv mods", mods)
        code, out = install(folder)
        show(f"pasta 'truediv mods' só com .{name}: instala", code == 0 and out is not None, f"{code} {out}")
        listed(fill(Path(out.split("|")[0]), APP))
        refused(f"   e não desinstala por cima dos .{name} do jogador", 6, folder, lambda: uninstall(Path(out.split("|")[0])))
    # A truncated or zeroed list does not block the player and still protects the data.
    for name, spoil in {"vazia": lambda b: b"", "zerada": lambda b: bytes(len(b)), "pela metade": lambda b: b[:len(b) // 2 & ~1],
                        "sem a última linha": lambda b: b[:-6]}.items():
        folder = listed(fill(ROOT / f"lista {name}", APP))
        file = folder / "resources" / "files.txt"
        file.write_bytes(spoil(file.read_bytes()))
        db = fill(folder, ["resources/engine/_internal/truediv.db"]) / "resources/engine/_internal/truediv.db"
        refused(f"lista {name}, com um banco no fundo", 6, folder, lambda: uninstall(folder))
        db.unlink()
        code, out = install(folder, TD_FLAG_isUpdated="1", **registered("HKCU", folder, "novo"))
        show(f"lista {name}: atualiza", code == 0 and tree(folder) == ["TrueDiv.exe"], f"{code} {tree(folder)}")


def registro():
    """Registry keys: HKCU, HKLM, missing directory, and malformed directory."""
    for mode in ("", "all"):
        mine, theirs = fill(ROOT / f"hkcu{mode}", APP), fill(ROOT / f"hklm{mode}", [*APP, "notas.txt"])
        env = registered("HKCU", mine, "velho") | registered("HKLM", theirs, "velho")
        refused(f"a da máquina (HKLM) tem um arquivo do jogador, modo '{mode}'", 6, theirs, trying(ROOT / "outro" / "TrueDiv", TD_MODE=mode, **env))
        show("   e a do usuário fica", len(tree(mine)) == len(APP) + 1)
    folder = fill(ROOT / "sem-local", [*APP, "notas.txt"])
    refused("sem a pasta no registro: vale a do desinstalador", 6, folder, trying(ROOT / "outro" / "TrueDiv", **registered("HKCU", folder, "velho", location=False)))
    shutil.copytree(folder, ROOT / "Local" / "Programs" / "truediv")
    clean = fill(ROOT / "sem-local-limpa", APP)
    refused("sem a pasta no registro: o desinstalador apagaria a padrão", 6, ROOT / "Local",
            trying(ROOT / "outro" / "TrueDiv", **registered("HKCU", clean, "velho", location=False)))
    (ROOT / "Local limpo" / "Outro programa").mkdir(parents=True)
    env = {"TD_HKCU_UninstallString": f'"{folder / "Uninstall TrueDiv.exe"}" /currentuser /x=C:\\a\\b'}
    refused("sem a pasta no registro, com um caminho nas opções", 6, folder, trying(ROOT / "outro" / "TrueDiv", LOCALAPPDATA=ROOT / "Local limpo", **env))
    unquoted = {"TD_HKCU_UninstallString": f"{clean}\\Uninstall TrueDiv.exe /currentuser"}
    for name, env in {"": registered("HKCU", clean, "velho", location=False), " nem aspas": unquoted}.items():
        code, out = install(ROOT / f"outro{name}" / "TrueDiv", LOCALAPPDATA=ROOT / "Local limpo", **env)
        show(f"sem a pasta no registro{name}, e nada alheio: instala", code == 0 and out is not None, f"{code} {out}")
    fill(clean, APP)
    for text in ("C:Users", "Users\\x", "\\Users", "\\\\.\\C:\\Users"):
        refused(f"pasta registrada que não é um caminho completo: {text}", 6, clean, trying(ROOT / "outro" / "TrueDiv", **registered("HKCU", clean, "velho", location=text)))
    refused("registro apontando para a raiz do disco", 6, clean, trying(ROOT / "outro" / "TrueDiv", **registered("HKCU", clean, "velho", location="C:\\")))
    env = registered("HKCU", clean, "velho", location=str(ROOT / "não existe"))
    code, out = install(ROOT / "nova" / "TrueDiv", **env | {"TD_HKCU_UninstallString": '"C:\\nao existe\\u.exe"'})
    show("registro velho de uma pasta que não existe mais não impede", code == 0 and out is not None, f"{code} {out}")


def juncao():
    """A directory junction inside the program directory."""
    photos = fill(ROOT / "fotos", ["a.png", "b.pak"])
    for level, name in (("resources/engine/_internal", "atalho"), ("resources/licenses", "atalho"), ("", "locales")):
        folder = fill(ROOT / f"juncao-fotos-{level.replace('/', '-')}", [item for item in APP if not (name == "locales" and item.startswith("locales"))])
        link = folder / level / name
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(photos)], check=True, capture_output=True, creationflags=FLAGS)
        refused(f"junção para uma pasta qualquer em {level or 'raiz'}\\{name}", 6, photos, lambda: uninstall(folder, TD_FLAG_isUpdated="1"))
        link.rmdir()
    player = fill(ROOT / "jogador" / "Roaming" / "TrueDiv", DATA)
    for level in ("", "resources", "resources/engine/_internal", "locales"):
        folder = fill(ROOT / f"juncao-{level.replace('/', '-')}", APP)
        link = folder / level / "atalho"
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(player)], check=True, capture_output=True, creationflags=FLAGS)
        refused(f"junção para os dados em {level or 'raiz'}: atualização", 6, player, trying(ROOT / "outro" / "TrueDiv", **registered("HKCU", folder, "velho")))
        refused(f"junção para os dados em {level or 'raiz'}: desinstalador", 6, player, lambda: uninstall(folder, TD_FLAG_isUpdated="1"))
        link.rmdir()


def desinstalador():
    """The uninstaller, with the directory it will actually delete."""
    folder, other = fill(ROOT / "un-aqui", APP), fill(ROOT / "un-registro", APP + CLONE)
    refused("silencioso: a pasta do registro, trocada depois da primeira conferência, é conferida", 6, other, lambda: uninstall(folder, TD_UN_INSTDIR=other))
    data = fill(ROOT / "un-roaming" / "TrueDiv", APP)
    refused("silencioso: a pasta do registro é a dos dados", 4, data, lambda: uninstall(folder, TD_UN_INSTDIR=data, APPDATA=data.parent))
    refused("o programa na pasta dos dados", 4, data, lambda: uninstall(data, APPDATA=data.parent))
    refused("--delete-app-data no desinstalador", 4, folder, lambda: uninstall(folder, TD_FLAG_isDeleteAppData="1"))
    for option in ("--delete-app-data", "--DELETE-APP-DATA", "--delete-app-data=1"):
        refused(f"{option} na linha de comando do desinstalador", 4, folder, lambda: uninstall(folder, args=option))
        refused(f"{option} na linha de comando do instalador", 4, folder, lambda: install(folder, args=[option]))
    refused("--delete-app-data no instalador", 4, folder, trying(folder, TD_FLAG_isDeleteAppData="1", **registered("HKCU", folder, "velho")))


def escolhida():
    """The selected directory."""
    folder = fill(ROOT / "antivirus" / "truediv", [name for name in APP if name != "TrueDiv.exe"])
    code, out = install(folder)
    show("o antivírus levou o TrueDiv.exe: reinstala no mesmo lugar", code == 0 and out == f"{folder}|{folder}\\TrueDiv.exe", f"{code} {out}")
    for name, flags in {"normal": {}, "elevada": {"TD_FLAG_UAC_IsInnerInstance": "1", "TD_FLAG_UAC_IsAdmin": "1", "TD_FLAG_NotSilent": "1"}}.items():
        clone = fill(ROOT / f"clone-novo-{name}" / "repo", ["README.md", ".git/HEAD"])
        code, out = install(clone, **flags)
        show(f"instalação nova no clone, {name}: vai para uma subpasta", code == 0 and out == f"{clone}\\TrueDiv|{clone}\\TrueDiv\\TrueDiv.exe", f"{code} {out}")
        refused(f"versão registrada num clone, {name}", 6, clone, trying(ROOT / "outro" / "TrueDiv", **flags, **registered("HKCU", fill(clone, APP), "velho")))
    refused("elevada e silenciosa (não acontece): sai com 3", 3, clone, lambda: install(clone, TD_FLAG_UAC_IsInnerInstance="1", TD_FLAG_UAC_IsAdmin="1"))
    clone = fill(ROOT / "clone-pacote" / "truediv", CLONE)
    refused("clone com a pasta truediv dentro: nem a subpasta serve", 6, clone, lambda: install(clone))
    occupied = fill(ROOT / "ocupada" / "Jogos", ["jogo.exe", "TrueDiv/anotações.txt"])
    refused("pasta alheia com uma subpasta TrueDiv ocupada", 6, occupied, lambda: install(occupied))
    roaming = ROOT / "nome comprido do perfil" / "Roaming comprido"
    (roaming / "TrueDiv").mkdir(parents=True)
    buffer = ctypes.create_unicode_buffer(600)
    ctypes.windll.kernel32.GetShortPathNameW(str(roaming / "TrueDiv"), buffer, 600)
    for cwd in (None, "C:\\", str(roaming)):
        refused(f"a pasta dos dados vazia, no formato curto, pasta atual={cwd}", 4, roaming, lambda: install(buffer.value, cwd=cwd, APPDATA=roaming))
    refused("/D= sem caminho completo", 4, roaming, lambda: install("C:Users", APPDATA=roaming))
    code, out = install(ROOT / "vazia" / "TrueDiv")
    show("instalação nova numa pasta que não existe", code == 0 and out.startswith(str(ROOT / "vazia" / "TrueDiv|")), f"{code} {out}")


try:
    prepare()
    for part in (normal, registrada, extras, registro, juncao, desinstalador, escolhida):
        if len(sys.argv) < 3 or part.__name__ in sys.argv[2:]:
            part()
finally:
    shutil.rmtree(WORK, ignore_errors=True)  # the temporary directory created by this script
print(f"{'tudo certo' if not failures else f'{len(failures)} falhas'}")
raise SystemExit(1 if failures else 0)

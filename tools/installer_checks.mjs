// Installer (overlay/installer/*.nsh and the `nsis` block in package.json): what must never change unnoticed. To prove the
// behavior, compile and run without installing anything: overlay/installer/check/close_app_check.py (fake processes) and
// folder_check.py (both sides of what can be deleted).
// Imported by engine_runtime_test.mjs (does not run on its own).
import assert from "node:assert/strict";
import fs from "node:fs";
import { test } from "node:test";

const overlay = (name) => fs.readFileSync(new URL(`../overlay/${name}`, import.meta.url), "utf-8").replace(/\r\n/g, "\n");
const code = (text) => text.replace(/^\s*;.*$/gm, "").replace(/\s;\s[^"'`\n]*$/gm, "");
const INSTALLER = code(overlay("installer/installer.nsh"));
const CLOSE = code(overlay("installer/close-app.nsh"));
const PATHS = code(overlay("installer/paths.nsh"));
const FOLDER = code(overlay("installer/folder.nsh"));
const ALL = `${INSTALLER}\n${CLOSE}\n${PATHS}\n${FOLDER}`;
const { build } = JSON.parse(overlay("package.json"));

const macro = (text, name) => {
  const start = text.search(new RegExp(`^\\s*!macro ${name}\\b`, "m"));
  assert.ok(start >= 0, `macro ${name}`);
  return text.slice(start, text.indexOf("!macroend", start));
};
function inOrder(text, ...marks) {
  const at = marks.map((mark) => text.search(mark));
  at.forEach((position, i) => assert.ok(position >= 0, `não achou ${marks[i]}`));
  assert.deepEqual(at, [...at].sort((a, b) => a - b), String(marks));
}

test("instalador: executável e NSIS usam o ICO do Breu com os sete tamanhos", () => {
  const { icon } = build.win;
  assert.equal(icon, "icon.ico");
  assert.equal(build.nsis.installerIcon, icon);
  assert.equal(build.nsis.uninstallerIcon, icon);

  const ico = fs.readFileSync(new URL(`../overlay/${build.directories.buildResources}/${icon}`, import.meta.url));
  assert.equal(ico.readUInt16LE(0), 0);
  assert.equal(ico.readUInt16LE(2), 1);
  const count = ico.readUInt16LE(4);
  const sizes = Array.from({ length: count }, (_, index) => {
    const entry = 6 + index * 16;
    return [ico.readUInt8(entry) || 256, ico.readUInt8(entry + 1) || 256];
  });
  assert.deepEqual(sizes, [16, 24, 32, 48, 64, 128, 256].map((size) => [size, size]));
});

test("pacote: inclui o PNG de 512 pixels usado pelas janelas", () => {
  const from = build.directories.buildResources;
  assert.ok(build.files.some((entry) => entry.from === from && entry.to === "electron" && entry.filter?.includes("icon.png")));

  const png = fs.readFileSync(new URL(`../overlay/${from}/icon.png`, import.meta.url));
  assert.equal(png.toString("ascii", 12, 16), "IHDR");
  assert.deepEqual([png.readUInt32BE(16), png.readUInt32BE(20)], [512, 512]);
});

test("instalador: nenhuma janela espera resposta no modo silencioso", () => {
  const boxes = ALL.split("\n").filter((line) => line.includes("MessageBox"));
  assert.ok(boxes.length >= 6);
  for (const box of boxes) assert.match(box, / \/SD ID(OK|NO|CANCEL)\b/, box.trim());
});

test("instalador: modo silencioso sem administrador sai com 3, antes de qualquer elevação, ao instalar e ao desinstalar", () => {
  const init = macro(INSTALLER, "customInit");
  inOrder(init, /\$\{if\} \$\{Silent\}/, /SetErrorLevel \$\{TD_EXIT_ADMIN\}\s+Quit/, /UAC_RunElevated/);
  const silent = macro(INSTALLER, "truedivSilentAdmin");
  inOrder(silent, /\$\{If\} \$\{Silent\}\s+\$\{AndIfNot\} \$\{UAC_IsAdmin\}/, /SetErrorLevel \$\{TD_EXIT_ADMIN\}\s+Quit/);
  inOrder(macro(INSTALLER, "customCheckAppRunning"), /!ifdef BUILD_UNINSTALLER\s+!insertmacro truedivSilentAdmin\s+!insertmacro truedivPrepare/, /!else\s+!insertmacro truedivBeforeInstall/);
  assert.match(CLOSE, /!define TD_EXIT_ADMIN 3\b/);
  assert.equal(ALL.match(/UAC_RunElevated/g).length, 1, "só a pergunta com janela eleva");
});

test("instalador: confere a pasta, fecha o app e o motor e só então os arquivos são tocados", () => {
  inOrder(macro(CLOSE, "truedivPrepare"), /truedivCheckFolder/, /truedivSweepAll/, /\(appRunning\)/, /truedivClose/, /\(appCannotBeClosed\)/);
  const close = CLOSE.slice(CLOSE.indexOf("Function ${UN}truedivClose"));
  inOrder(close, /StrCpy \$R1 1\b/, /TD_CLOSE_MS/, /Call \$\{UN\}truedivWait/, /StrCpy \$R1 2\s+Call \$\{UN\}truedivSweepAll/, /TD_KILL_MS/);
  // The app waits for the engine to save: the installer waits longer than that before forcing termination.
  const [, engine] = overlay("electron/main.cjs").match(/ENGINE_QUIT_MS = (\d+)/);
  const [, wait] = CLOSE.match(/!define TD_CLOSE_MS (\d+)/);
  assert.ok(Number(wait) >= Number(engine) + 5000, `${wait} para ${engine}`);
  assert.doesNotMatch(ALL, /TD_ENGINE_MS/, "o motor morre junto com o app: não há prazo só para ele");
});

test("instalador: quem apaga é conferido nos dois lados, com a pasta final, e a da versão registrada também (HKCU e HKLM)", () => {
  const install = macro(INSTALLER, "truedivBeforeInstall");
  inOrder(install, /truedivCheckFolder/, /Call truedivRegistered/, /truedivRefuse \$R2 \$R3/, /Call truedivContent/, /StrCpy \$INSTDIR "\$INSTDIR\\[\s\S]*Call truedivContent/, /truedivRefuse \$R2 \$INSTDIR/, /truedivPrepare/);
  const header = INSTALLER.slice(INSTALLER.indexOf("!macro customHeader"), INSTALLER.indexOf("!macro truedivRegisteredIn"));
  inOrder(header, /!ifndef BUILD_UNINSTALLER/, /truedivRegisteredIn HKCU/, /truedivRegisteredIn HKLM/, /Section "-truediv"/, /UAC_IsInnerInstance/, /truedivBeforeInstall/);
  inOrder(macro(INSTALLER, "truedivRegisteredIn"), /UninstallString/, /InstallLocation/, /truedivQuoted/, /truedivParent/, /truedivUnsafe/, /LOCALAPPDATA[\s\S]*truedivUnsafe/);
  assert.match(macro(INSTALLER, "customUnInstall"), /!insertmacro truedivCheckFolder/);
  inOrder(macro(CLOSE, "truedivCheckFolder"), /"--delete-app-data"/, /isDeleteAppData/, /TD_EXIT_FOLDER\}\s+Quit/, /truedivDataFolder[\s\S]*TD_EXIT_FOLDER\}\s+Quit/, /!ifdef BUILD_UNINSTALLER/, /un\.truedivContent/, /truedivRefuse \$R2 \$INSTDIR/);
  inOrder(macro(CLOSE, "truedivRefuse"), /SetErrorLevel \$\{TD_EXIT_CONTENT\}\s+Quit/);
  assert.match(CLOSE, /!define TD_EXIT_CONTENT 6\b/);
});

test("instalador: os exes e a pasta de dados são os do app, e nada depende de PowerShell, taskkill ou cmd", () => {
  const runtime = overlay("electron/engine-runtime.cjs");
  assert.match(CLOSE, /"\$INSTDIR\\\$\{PRODUCT_FILENAME\}\.exe"/);
  assert.match(CLOSE, /"\$INSTDIR\\resources\\engine\\truediv-engine\.exe"/);
  assert.match(runtime, /process\.resourcesPath, 'engine', 'truediv-engine\.exe'/);
  assert.equal(build.extraResources[0].to, "engine");
  const [, folder] = runtime.match(/DATA_FOLDER = '(\w+)'/);
  assert.match(PATHS, new RegExp(`ReadEnvStr \\$0 APPDATA[\\s\\S]*StrCpy \\$R1 "\\$0\\\\${folder}"`));
  assert.doesNotMatch(ALL, /powershell|taskkill|cmd\.exe|nsExec|ExecWait|ExecShell/i);
});

test("instalador: a pasta dos dados é reconhecida pela identidade, não pelo texto (curto, .., UNC, prefixo e junção)", () => {
  const body = (name) => PATHS.slice(PATHS.indexOf(`Function \${UN}${name}`), PATHS.indexOf("FunctionEnd", PATHS.indexOf(`Function \${UN}${name}`)));
  inOrder(body("truedivInside"), /truedivKey/, /truedivReal/, /[{]Do[}]/, /truedivParent/);
  assert.equal(body("truedivInside").split("truedivKey").length - 1, 2, "a do destino e a de cada pasta acima");
  inOrder(body("truedivKey"), /truedivFull/, /CreateFileW/, /GetFileInformationByHandle/);
  inOrder(body("truedivReal"), /truedivFull/, /CreateFileW/, /GetFinalPathNameByHandleW/);
  inOrder(body("truedivMixed"), /truedivComplete/, /StrCpy \$R2 1/, /ReadEnvStr \$0 APPDATA/, /truedivInside/, /truedivInside/);
  assert.equal(body("truedivMixed").match(/Call \$\{UN\}truedivInside/g).length, 2, "o programa dentro dos dados, e os dados dentro do programa");
  inOrder(body("truedivDataFolder"), /StrCpy \$R0 \$INSTDIR/, /truedivMixed/);
  // A path that is not absolute, and "C:" (the root), never go through the current process directory.
  inOrder(body("truedivFull"), /truedivComplete/, /\$1 > 2/, /GetFullPathNameW/);
  inOrder(body("truedivKey"), /truedivComplete/, /[{]DoWhile[}] \$2 = 1/, /CreateFileW/);
  const sweep = CLOSE.slice(CLOSE.indexOf("Function ${UN}truedivSweep"), CLOSE.indexOf("FunctionEnd"));
  assert.equal(sweep.match(/Call \$\{UN\}truedivKey/g).length, 2, "e o exe que se fecha, também");
});

test("instalador: nada nosso apaga arquivo, pasta ou chave; os dados ficam ao atualizar e ao desinstalar", () => {
  assert.doesNotMatch(ALL, /^\s*(RMDir|Delete|DeleteRegKey|DeleteRegValue|Rename)\b/m);
  assert.doesNotMatch(ALL, /!macro (customRemoveFiles|customInstall)\b/);
  assert.equal(build.nsis.deleteAppDataOnUninstall, false);
  assert.equal(build.nsis.perMachine, false);
  assert.equal(build.nsis.oneClick, false);
  assert.equal(build.nsis.packElevateHelper, false, "sem atualizador, o ajudante de elevação não vai no pacote");
  for (const key of ["script", "include", "warningsAsErrors"]) assert.ok(!(key in build.nsis), key);
});

test("instalador: pasta dos dados é recusada na tela, no silencioso e no desinstalador", () => {
  inOrder(CLOSE, /Function \.onVerifyInstDir/, /Call truedivDataFolder/, /Abort/);
  assert.equal(macro(CLOSE, "truedivCheckFolder").match(/SetErrorLevel \$\{TD_EXIT_FOLDER\}\s+Quit/g).length, 2);
});

test("instalador: o que não é do programa impede, até no fundo da pasta e por atalho de pasta; com a lista do build, arquivo por arquivo", () => {
  const scan = FOLDER.slice(FOLDER.indexOf("Function ${UN}truedivScan"), FOLDER.indexOf("Function ${UN}truedivOurs"));
  inOrder(scan, /FindFirst/, /\$1 == ""\s+StrCpy \$R2 \$R0/, /GetFileAttributesW/, /& 0x400/, /Call \$\{UN\}truedivScan/, /Call \$\{UN\}truedivOurs/, /\$3 == ""\s+StrCpy \$R2 \$5/);
  assert.match(FOLDER, /resources\\files\.txt/);
  assert.match(FOLDER, /wcsstr/);
  // .dll and .pak: with the list, only files listed in it, in the root and in locales.
  assert.equal(FOLDER.match(/!insertmacro TRUEDIV_BY_EXTENSION/g).length, 2);
  inOrder(macro(FOLDER, "TRUEDIV_BY_EXTENSION"), /\$R4 = 0\s+StrCpy \$3 1/, /\$\{Else\}\s+!insertmacro TRUEDIV_IN_LIST/);
  assert.doesNotMatch(FOLDER, /\$4 == "\.(dll|pak)"\s+StrCpy \$3 1/);
});

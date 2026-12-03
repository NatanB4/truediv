; Os dois lados do instalador, sem instalar nada: o installer.nsh de verdade com a seção e o desinstalador do electron-builder
; (trechos do template, tirados por folder_check.py), e o registro trocado por variáveis de ambiente. Cada um só apaga dentro de
; TD_ROOT, a pasta temporária da prova. Compilado duas vezes: com BUILD_UNINSTALLER, escreve o desinstalador (UNOUT).
Unicode true
RequestExecutionLevel user
SilentInstall silent
Name "truediv-folder-check"
OutFile "${OUT}"
!define PRODUCT_NAME "TrueDiv"
!define PRODUCT_FILENAME "TrueDiv"
!define APP_FILENAME "truediv"
!define UNINSTALL_FILENAME "Uninstall TrueDiv.exe"
!define INSTALL_REGISTRY_KEY "Software\truediv-folder-check"
!define UNINSTALL_REGISTRY_KEY "Software\truediv-folder-check-u"
!define allowToChangeInstallationDirectory
!include LogicLib.nsh
!include FileFunc.nsh

; Opções da linha de comando e UAC: por variável de ambiente.
!macro _flag _a _b _t _f
  ReadEnvStr $R9 "TD_FLAG_${_b}"
  StrCmp "$R9" "1" `${_t}` `${_f}`
!macroend
!define isUpdated `"" flag isUpdated`
!define isForAllUsers `"" flag isForAllUsers`
!define isForCurrentUser `"" flag isForCurrentUser`
!define isDeleteAppData `"" flag isDeleteAppData`
!define isKeepShortcuts `"" flag isKeepShortcuts`
!define UAC_IsAdmin `"" flag UAC_IsAdmin`
!define UAC_IsInnerInstance `"" flag UAC_IsInnerInstance`
; A prova roda sempre em silêncio; TD_FLAG_NotSilent faz o código achar que há janela (as caixas continuam respondendo sozinhas).
!undef Silent
!macro _WithWindow _a _b _t _f
  ReadEnvStr $R9 TD_FLAG_NotSilent
  StrCmp "$R9" "1" `${_f}` `${_t}`
!macroend
!define Silent `"" WithWindow ""`
!macro UAC_RunElevated
  StrCpy $0 1223
!macroend
!macro truedivReadReg VAR ROOT KEY NAME
  ReadEnvStr ${VAR} "TD_${ROOT}_${NAME}"
!macroend
LangString appRunning 1033 "aberto"
LangString appClosing 1033 "fechando"
LangString appCannotBeClosed 1033 "não fechou"
LangString uninstallFailed 1033 "falhou"

!addincludedir "${SOURCES}"
!include "${SOURCES}\installer.nsh"

!ifdef BUILD_UNINSTALLER
  Function .onInit
    WriteUninstaller "${UNOUT}"
    SetErrorLevel 0
    Quit
  FunctionEnd
  Section
  SectionEnd

  !include "${TEMPLATE}\remove-functions.nsh"

  Function un.checkAppRunning
    !insertmacro customCheckAppRunning
  FunctionEnd

  ; A ordem do uninstaller.nsh: SetOutPath (muda a pasta atual do processo), a conferência e só então a pasta do registro.
  Function un.onInit
    SetOutPath $INSTDIR
    SetSilent silent
    InitPluginsDir
    Call un.checkAppRunning
    ReadEnvStr $R1 TD_UN_INSTDIR
    ${If} $R1 != ""
      StrCpy $INSTDIR $R1
    ${EndIf}
  FunctionEnd

  Section "un.Uninstall"
    !insertmacro customUnInstall
    ; trava da prova
    ReadEnvStr $R7 TD_ROOT
    StrLen $R8 $R7
    GetFullPathName $R6 "$INSTDIR"
    StrCpy $R6 $R6 $R8
    ${If} $R7 == ""
    ${OrIf} $R6 != $R7
      SetErrorLevel 98
      Quit
    ${EndIf}
    !include "${TEMPLATE}\remove.nsh"
  SectionEnd
!else
  Var appExe
  Var installMode
  Var hasPerMachineInstallation
  Var perMachineInstallationFolder
  Var isForceMachineInstall
  Var isForceCurrentInstall
  !include "${TEMPLATE}\installUtil.nsh"
  !insertmacro customHeader

  Function .onInit
    SetOutPath $TEMP
    ReadEnvStr $INSTDIR TD_DIR
    StrCpy $hasPerMachineInstallation "0"
    StrCpy $installMode "CurrentUser"
    ReadEnvStr $0 TD_MODE
    ${If} $0 != ""
      StrCpy $installMode $0
    ${EndIf}
    !insertmacro customInit
  FunctionEnd

  Section "install"
    InitPluginsDir
    StrCpy $appExe "$INSTDIR\TrueDiv.exe"
    ${IfNot} ${UAC_IsInnerInstance}
      !insertmacro customCheckAppRunning
    ${EndIf}
    !insertmacro uninstallOldVersion SHELL_CONTEXT
    !insertmacro handleUninstallResult SHELL_CONTEXT
    ${If} $installMode == "all"
      !insertmacro uninstallOldVersion HKEY_CURRENT_USER
      !insertmacro handleUninstallResult HKEY_CURRENT_USER
    ${EndIf}
    ; "instala": só o exe novo, e só dentro da pasta da prova
    ReadEnvStr $R7 TD_ROOT
    StrLen $R8 $R7
    StrCpy $R6 $INSTDIR $R8
    ${If} $R7 == ""
    ${OrIf} $R6 != $R7
      SetErrorLevel 98
      Quit
    ${EndIf}
    SetOutPath $INSTDIR
    FileOpen $0 "$INSTDIR\TrueDiv.exe" w
    FileWrite $0 "novo"
    FileClose $0
    ReadEnvStr $1 TD_OUT
    FileOpen $0 "$1" w
    FileWriteUTF16LE $0 "$INSTDIR|$appExe"
    FileClose $0
  SectionEnd
!endif

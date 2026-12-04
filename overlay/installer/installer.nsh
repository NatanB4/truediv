; TrueDiv installer (electron-builder, assisted NSIS). Included on its own as installer.nsh from the build
; resources folder (directories.buildResources = installer). See the installation mode section in docs/instalador.md.
;
; Installs per user (%LOCALAPPDATA%\Programs\TrueDiv) without administrator privileges. With oneClick: false and
; perMachine: false, electron-builder would show its all-users versus current-user page.
; This installer skips that page and updates an existing installation in place, preserving
; %APPDATA%\TrueDiv (database, screenshots, and verified seed).
;
; Existing all-users installation from an older build under Program Files:
; - com janela e sem administrador: oferece "Atualizar a versão instalada" e só então pede administrador (UAC);
;   The elevated instance updates in place.
; In silent mode without administrator privileges, electron-builder would request elevation without a window and wait indefinitely.
;   This installer exits immediately with code 3.
; As administrator, update in place without prompting.
;
; Exit codes: 2 previous version could not be removed, 3 administrator privileges required,
; 4 program folder is the data folder, 5 app could not be closed, 6 selected or existing folder contains unrelated entries.

!include "close-app.nsh"

; Called before touching any files: at the start of the install section and, in the silent uninstaller used for upgrades,
; before deciding whether to request elevation.
!macro customCheckAppRunning
  !ifdef BUILD_UNINSTALLER
    !insertmacro truedivSilentAdmin
    !insertmacro truedivPrepare
  !else
    !insertmacro truedivBeforeInstall
    StrCpy $appExe "$INSTDIR\${PRODUCT_FILENAME}.exe"
  !endif
!macroend

; If the chosen folder contains unrelated entries such as a repository clone, use a dedicated subfolder.
; Exit without changes if that subfolder is also unsuitable or the registered installation folder cannot be deleted.
!macro truedivBeforeInstall
  !insertmacro truedivCheckFolder
  Call truedivRegistered
  !insertmacro truedivRefuse $R2 $R3
  StrCpy $R0 $INSTDIR
  Call truedivContent
  ${If} $R2 != ""
    StrCpy $INSTDIR "$INSTDIR\${PRODUCT_FILENAME}"
    StrCpy $R0 $INSTDIR
    Call truedivContent
    !insertmacro truedivRefuse $R2 $INSTDIR
  ${EndIf}
  !insertmacro truedivPrepare
!macroend

; Registry lookup, replaced in the test (check/folder_check.py).
!ifmacrondef truedivReadReg
  !macro truedivReadReg VAR ROOT KEY NAME
    ReadRegStr ${VAR} ${ROOT} "${KEY}" ${NAME}
  !macroend
!endif

; Included after the electron-builder definitions (registry keys and UAC) and before the install section.
!macro customHeader
  !ifndef BUILD_UNINSTALLER
    ; The prior version's own uninstaller removes it from the registered folder, regardless of the folder selected now.
    ; Older uninstallers skip checks. Return the first unrelated entry from either folder (or "") in $R2 and the folder in $R3.
    Function truedivRegistered
      Push $0
      Push $R0
      StrCpy $R2 ""
      StrCpy $R3 ""
      !insertmacro truedivRegisteredIn HKCU
      !insertmacro truedivRegisteredIn HKLM
      Pop $R0
      Pop $0
    FunctionEnd

    ; The elevated instance skips the install section check. Run this check first, with the folder already selected.
    Section "-truediv"
      ${If} ${UAC_IsInnerInstance}
        ${If} ${Silent}
          SetErrorLevel ${TD_EXIT_ADMIN}
          Quit
        ${EndIf}
        !insertmacro truedivBeforeInstall
      ${EndIf}
    SectionEnd
  !endif
!macroend

!macro truedivRegisteredIn ROOT
  ${If} $R2 == ""
    !insertmacro truedivReadReg $0 ${ROOT} "${UNINSTALL_REGISTRY_KEY}" UninstallString
    !ifdef UNINSTALL_REGISTRY_KEY_2
      ${If} $0 == ""
        !insertmacro truedivReadReg $0 ${ROOT} "${UNINSTALL_REGISTRY_KEY_2}" UninstallString
      ${EndIf}
    !endif
    !insertmacro truedivReadReg $R0 ${ROOT} "${INSTALL_REGISTRY_KEY}" InstallLocation
    ${If} $0 != ""
    ${AndIf} $R0 == ""
      ; Without a registered folder, the installer passes the uninstaller folder and the uninstaller deletes its default folder.
      Push $0
      Call truedivQuoted
      Call truedivParent
      Pop $R0
      ${If} $R0 != ""
        Call truedivUnsafe
        StrCpy $R3 $R0
      ${EndIf}
      ReadEnvStr $R0 LOCALAPPDATA
      StrCpy $R0 "$R0\Programs\${APP_FILENAME}"
    ${EndIf}
    ${If} $0 != ""
    ${AndIf} $R2 == ""
      Call truedivUnsafe
      StrCpy $R3 $R0
    ${EndIf}
  ${EndIf}
!macroend

; Recheck the folder that will actually be deleted. The silent uninstaller switches to the registered path after
; the first check (initMultiUser).
!macro customUnInstall
  !insertmacro truedivCheckFolder
!macroend

; In a silent all-users uninstall without administrator privileges, electron-builder would request UAC without a window
; and wait indefinitely. Exit with code 3 before making changes, as in initMultiUser.
!macro truedivSilentAdmin
  ${If} ${Silent}
  ${AndIfNot} ${UAC_IsAdmin}
    ReadRegStr $R0 HKLM "${INSTALL_REGISTRY_KEY}" InstallLocation
    ReadRegStr $R1 HKCU "${INSTALL_REGISTRY_KEY}" InstallLocation
    ${If} ${isForAllUsers}
      StrCpy $R0 "todos"
      StrCpy $R1 ""
    ${EndIf}
    ${If} ${isForCurrentUser}
      StrCpy $R0 ""
    ${EndIf}
    ${If} $R0 != ""
    ${AndIf} $R1 == ""
      SetErrorLevel ${TD_EXIT_ADMIN}
      Quit
    ${EndIf}
  ${EndIf}
!macroend

; The previous version could not be removed. The standard warning has no automatic response,
; so the silent installer would wait indefinitely for the dialog.
!macro truedivUninstallResult
  IfErrors 0 +3
  DetailPrint "Não foi possível iniciar o desinstalador da versão anterior."
  Return
  ${If} $R0 != 0
    MessageBox MB_OK|MB_ICONEXCLAMATION "$(uninstallFailed): $R0" /SD IDOK
    SetErrorLevel 2
    Quit
  ${EndIf}
!macroend
!macro customUnInstallCheck
  !insertmacro truedivUninstallResult
!macroend
!macro customUnInstallCheckCurrentUser
  !insertmacro truedivUninstallResult
!macroend

!macro customInit
  ${if} $hasPerMachineInstallation == "1"
  ${andIfNot} ${UAC_IsAdmin}
    ${if} ${Silent}
      SetErrorLevel ${TD_EXIT_ADMIN}
      Quit
    ${endIf}
    MessageBox MB_YESNO|MB_ICONQUESTION "Existe uma versão do TrueDiv instalada para todos os usuários em $perMachineInstallationFolder.$\r$\n$\r$\nAtualizar a versão instalada? O Windows vai pedir permissão de administrador. Seus dados (sessões, banco e capturas) ficam como estão." /SD IDNO IDYES truedivElevate
    SetErrorLevel ${TD_EXIT_ADMIN}
    Quit
    truedivElevate:
    ; The elevated instance runs this installer as administrator and updates the existing installation.
    !insertmacro UAC_RunElevated
    ${if} $0 == 0
      SetErrorLevel $1
    ${elseIf} $0 == 1223
      MessageBox MB_OK|MB_ICONEXCLAMATION "Atualização cancelada: o Windows não deu a permissão de administrador. Nada foi alterado." /SD IDOK
      SetErrorLevel ${TD_EXIT_ADMIN}
    ${else}
      MessageBox MB_OK|MB_ICONSTOP "Não foi possível pedir a permissão de administrador (erro $0). Nada foi alterado." /SD IDOK
      SetErrorLevel ${TD_EXIT_ADMIN}
    ${endIf}
    Quit
  ${endIf}
!macroend

!ifndef BUILD_UNINSTALLER
  !macro customInstallMode
    ; With administrator privileges (including the elevated instance above), update an existing
    ; all-users installation in place instead of installing a second copy.
    ${if} $hasPerMachineInstallation == "1"
    ${andIf} ${UAC_IsAdmin}
      StrCpy $isForceMachineInstall "1"
    ${else}
      StrCpy $isForceCurrentInstall "1"
    ${endIf}
  !macroend
!endif

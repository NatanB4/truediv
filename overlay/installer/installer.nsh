; Instalador do TrueDiv (electron-builder, NSIS assistido). Incluído sozinho: é o `installer.nsh` da pasta de
; recursos do build (`directories.buildResources` = `installer`). Ver docs/instalador.md, "Modo de instalação".
;
; Instala por usuário (%LOCALAPPDATA%\Programs\TrueDiv), sem pedir administrador: com `oneClick: false` e
; `perMachine: false`, o electron-builder mostraria a página "para todos os usuários / só para mim"; aqui ela
; some. O mesmo instalador atualiza uma instalação anterior no mesmo lugar, sem mexer nos dados
; (%APPDATA%\TrueDiv: banco, capturas, semente já conferida).
;
; Instalação para todos os usuários (de um build antigo, em Program Files):
; - com janela e sem administrador: oferece "Atualizar a versão instalada" e só então pede administrador (UAC);
;   a instância elevada atualiza no mesmo lugar;
; - modo silencioso sem administrador: o electron-builder pediria elevação sem janela e ficaria parado para
;   sempre; aqui ele sai logo com o código 3;
; - como administrador: atualiza no mesmo lugar, sem perguntar.
;
; Códigos de saída: 2 a versão anterior não pôde ser removida; 3 precisa de administrador; 4 a pasta do programa é a dos
; dados; 5 o app não pôde ser encerrado; 6 a pasta escolhida, ou a da versão instalada, tem o que o instalador não pôs.

!include "close-app.nsh"

; Chamado antes de qualquer arquivo ser tocado: no instalador, no começo da seção; no desinstalador silencioso (o da
; atualização), antes até de ele decidir se pede administrador.
!macro customCheckAppRunning
  !ifdef BUILD_UNINSTALLER
    !insertmacro truedivSilentAdmin
    !insertmacro truedivPrepare
  !else
    !insertmacro truedivBeforeInstall
    StrCpy $appExe "$INSTDIR\${PRODUCT_FILENAME}.exe"
  !endif
!macroend

; A pasta escolhida já tem coisas de outra pessoa (o clone do repositório, por exemplo)? O programa vai para uma subpasta só dele;
; se nem ela serve, ou se a versão registrada está numa pasta que não pode ser apagada, sai sem mexer em nada.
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

; Leitura do registro, trocada por outra na prova (check/folder_check.py).
!ifmacrondef truedivReadReg
  !macro truedivReadReg VAR ROOT KEY NAME
    ReadRegStr ${VAR} ${ROOT} "${KEY}" ${NAME}
  !macroend
!endif

; Incluído depois das definições do electron-builder (chaves do registro, UAC) e antes da seção de instalar.
!macro customHeader
  !ifndef BUILD_UNINSTALLER
    ; Quem apaga a versão anterior é o desinstalador DELA, na pasta que está no registro (e não na que o jogador escolheu agora); o
    ; de um build antigo não confere nada. Devolve em $R2 o que há numa dessas pastas e não é do programa ("" se nada) e em $R3 a pasta.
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

    ; A instância elevada pula a conferência da seção de instalar: esta vem antes, com a pasta já escolhida.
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
      ; sem a pasta no registro: o instalador passa a do desinstalador, e o desinstalador apaga a padrão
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

; Última conferência, já com a pasta que vai ser apagada: o desinstalador silencioso troca a dele pela do registro depois da
; primeira (initMultiUser).
!macro customUnInstall
  !insertmacro truedivCheckFolder
!macroend

; Desinstalador silencioso de uma instalação para todos os usuários, sem administrador: o electron-builder pediria o UAC
; sem janela e ficaria parado para sempre. Sai com o código 3, sem mexer em nada. A mesma escolha do `initMultiUser`.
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

; A versão anterior não pôde ser removida: no modo padrão, o aviso não tem resposta automática e o instalador silencioso
; ficaria parado numa janela.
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
    ; A instância elevada roda este mesmo instalador como administrador e atualiza a instalação existente.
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
    ; Como administrador (inclusive a instância elevada acima), diante de uma instalação para todos os
    ; usuários, atualiza ela em vez de criar outra ao lado.
    ${if} $hasPerMachineInstallation == "1"
    ${andIf} ${UAC_IsAdmin}
      StrCpy $isForceMachineInstall "1"
    ${else}
      StrCpy $isForceCurrentInstall "1"
    ${endIf}
  !macroend
!endif

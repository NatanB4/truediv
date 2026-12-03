; Encerra o TrueDiv e o motor desta instalação antes de mexer nos arquivos, e confere se a pasta é do programa.
; Incluído por installer.nsh; as funções valem no instalador e, com o prefixo `un.`, no desinstalador.
;
; O jeito padrão do electron-builder depende do PowerShell, encerra à força logo de cara e, sem o PowerShell (política da
; empresa), só vê o TrueDiv.exe: o truediv-engine.exe ficava preso na pasta. Aqui é a API do Windows, pelo caminho completo
; de cada exe (outra instalação ou uma cópia de teste aberta não é tocada): primeiro o pedido para fechar, para o motor
; gravar o mapa em andamento, e só depois do prazo o encerramento.

!include LogicLib.nsh
!include "${__FILEDIR__}\paths.nsh"
!include "${__FILEDIR__}\folder.nsh"

!define TD_CLOSE_MS 15000 ; para o app e o motor saírem sozinhos; o app espera até 8 s o motor gravar (ENGINE_QUIT_MS, main.cjs)
!define TD_KILL_MS 5000 ; para o encerrado sumir da lista (num PC ocupado, demora)
!define TD_EXIT_ADMIN 3 ; precisa de administrador
!define TD_EXIT_FOLDER 4 ; a pasta é a dos dados do jogador
!define TD_EXIT_RUNNING 5 ; o app não pôde ser encerrado
!define TD_EXIT_CONTENT 6 ; a pasta que seria apagada tem o que o instalador não pôs

!macro TRUEDIV_FUNCTIONS UN

; $R0: caminho completo do exe. $R1: 0 só conta, 1 pede para fechar, 2 encerra. Devolve em $R2 quantos continuam no ar.
Function ${UN}truedivSweep
  Push $0 ; foto dos processos
  Push $1 ; PROCESSENTRY32W
  Push $2 ; há mais?
  Push $3 ; pid
  Push $4 ; nome do exe
  Push $5 ; processo aberto
  Push $6 ; caminho do exe dele
  Push $7
  Push $8
  Push $9 ; janela

  StrCpy $R2 0
  System::Call 'kernel32::CreateToolhelp32Snapshot(i 2, i 0) p .r0'
  System::Alloc 556
  Pop $1
  System::Call '*$1(i 556)'
  System::Call 'kernel32::Process32FirstW(p r0, p r1) i .r2'
  ${While} $2 <> 0
    System::Call '*$1(i, i, i .r3, p, i, i, i, i, i, &w260 .r4)'
    StrLen $7 $4
    StrCpy $8 $R0 "" -$7
    ${If} $8 == $4
      ; encerrar (0x1) + consultar (0x1000) + esperar (0x100000); sem direito de encerrar, só consultar e esperar
      System::Call 'kernel32::OpenProcess(i 0x101001, i 0, i r3) p .r5'
      ${If} $5 = 0
        System::Call 'kernel32::OpenProcess(i 0x101000, i 0, i r3) p .r5'
      ${EndIf}
      ${If} $5 <> 0
        StrCpy $7 ${NSIS_MAX_STRLEN}
        System::Call 'kernel32::QueryFullProcessImageNameW(p r5, i 0, w .r6, *i r7 r7) i .r8'
        ; o mesmo arquivo, qualquer que seja o jeito de escrever o caminho (curto, com .., UNC, junção)
        Push $6
        Call ${UN}truedivKey
        Pop $7
        Push $R0
        Call ${UN}truedivKey
        Pop $8
        ${If} $7 == $8
          ${If} $R1 = 1
            StrCpy $9 0
            ${Do}
              System::Call 'user32::FindWindowExW(p 0, p r9, w "Chrome_WidgetWin_1", p 0) p .r9'
              ${If} $9 = 0
                ${ExitDo}
              ${EndIf}
              System::Call 'user32::GetWindowThreadProcessId(p r9, *i .r8) i'
              ${If} $8 = $3
                System::Call 'user32::PostMessageW(p r9, i 0x10, p 0, p 0)'
              ${EndIf}
            ${Loop}
          ${ElseIf} $R1 = 2
            System::Call 'kernel32::TerminateProcess(p r5, i 1)'
            System::Call 'kernel32::WaitForSingleObject(p r5, i 3000)'
          ${EndIf}
          ; 258 (WAIT_TIMEOUT): ainda vivo
          System::Call 'kernel32::WaitForSingleObject(p r5, i 0) i .r8'
          ${If} $8 = 258
            IntOp $R2 $R2 + 1
          ${EndIf}
        ${EndIf}
        System::Call 'kernel32::CloseHandle(p r5)'
      ${EndIf}
    ${EndIf}
    System::Call 'kernel32::Process32NextW(p r0, p r1) i .r2'
  ${EndWhile}
  System::Free $1
  System::Call 'kernel32::CloseHandle(p r0)'

  Pop $9
  Pop $8
  Pop $7
  Pop $6
  Pop $5
  Pop $4
  Pop $3
  Pop $2
  Pop $1
  Pop $0
FunctionEnd

; $R1 como acima, no app e no motor. Devolve em $R2 a soma.
Function ${UN}truedivSweepAll
  Push $0
  StrCpy $R0 "$INSTDIR\${PRODUCT_FILENAME}.exe"
  Call ${UN}truedivSweep
  StrCpy $0 $R2
  StrCpy $R0 "$INSTDIR\resources\engine\truediv-engine.exe"
  Call ${UN}truedivSweep
  IntOp $R2 $R2 + $0
  Pop $0
FunctionEnd

; Espera até $R3 ms por todos saírem. Devolve em $R2 quantos ficaram.
Function ${UN}truedivWait
  Push $0
  Push $1
  StrCpy $R1 0
  System::Call 'kernel32::GetTickCount() i .r0'
  ${Do}
    Call ${UN}truedivSweepAll
    System::Call 'kernel32::GetTickCount() i .r1'
    IntOp $1 $1 - $0
    ${If} $R2 = 0
    ${OrIf} $1 >= $R3
      ${ExitDo}
    ${EndIf}
    Sleep 250
  ${Loop}
  Pop $1
  Pop $0
FunctionEnd

; Fecha o app e o motor. Devolve em $R2 quantos não puderam ser fechados.
Function ${UN}truedivClose
  Push $R1
  Push $R3
  StrCpy $R1 1
  Call ${UN}truedivSweepAll
  ${If} $R2 > 0
    StrCpy $R3 ${TD_CLOSE_MS}
    Call ${UN}truedivWait
  ${EndIf}
  ${If} $R2 > 0
    ; não saiu: encerra os dois. O motor do app de verdade morre junto com ele (o Node põe o filho num job do Windows).
    StrCpy $R1 2
    Call ${UN}truedivSweepAll
    ${If} $R2 > 0
      StrCpy $R3 ${TD_KILL_MS}
      Call ${UN}truedivWait
    ${EndIf}
  ${EndIf}
  Pop $R3
  Pop $R1
FunctionEnd

!macroend

!ifdef BUILD_UNINSTALLER
  !insertmacro TRUEDIV_PATHS "un."
  !insertmacro TRUEDIV_FOLDER "un."
  !insertmacro TRUEDIV_FUNCTIONS "un."
  !define TD_UN "un."
  !define TD_FOLDER_TEXT "Desinstalar apagaria os dois. Nada foi alterado."
!else
  !insertmacro TRUEDIV_PATHS ""
  !insertmacro TRUEDIV_FOLDER ""
  !insertmacro TRUEDIV_REGISTERED_FOLDER
  !insertmacro TRUEDIV_FUNCTIONS ""
  !define TD_UN ""
  !define TD_FOLDER_TEXT "Escolha outra pasta para o programa. Nada foi alterado."

  ; Na escolha da pasta, o botão de instalar fica desligado na pasta dos dados.
  Function .onVerifyInstDir
    Push $R2
    Call truedivDataFolder
    ${If} $R2 = 1
      Pop $R2
      Abort
    ${EndIf}
    Pop $R2
  FunctionEnd
!endif

; A pasta que vai ser apagada ou gravada ($INSTDIR) é a dos dados? E, no desinstalador, tem o que o instalador não pôs? Sai com o
; código próprio, sem mexer em nada.
!macro truedivCheckFolder
  ; opção escondida do electron-builder que apaga a pasta dos dados inteira (o desinstalador a procura de um jeito, o instalador de outro)
  ClearErrors
  ${GetParameters} $R0
  ${GetOptions} $R0 "--delete-app-data" $R1
  ${IfNot} ${Errors}
  ${OrIf} ${isDeleteAppData}
    MessageBox MB_OK|MB_ICONSTOP "A opção --delete-app-data apagaria os seus dados do TrueDiv. Nada foi alterado." /SD IDOK
    SetErrorLevel ${TD_EXIT_FOLDER}
    Quit
  ${EndIf}
  Call ${TD_UN}truedivDataFolder
  ${If} $R2 = 1
    MessageBox MB_OK|MB_ICONSTOP "A pasta do programa ($INSTDIR) é a mesma dos seus dados do TrueDiv, ou não é um caminho completo. ${TD_FOLDER_TEXT}" /SD IDOK
    SetErrorLevel ${TD_EXIT_FOLDER}
    Quit
  ${EndIf}
  !ifdef BUILD_UNINSTALLER
    StrCpy $R0 $INSTDIR
    Call un.truedivContent
    !insertmacro truedivRefuse $R2 $INSTDIR
  !endif
!macroend

; ITEM: o que está na pasta FOLDER e não é do programa ("" se nada).
!macro truedivRefuse ITEM FOLDER
  ${If} "${ITEM}" != ""
    MessageBox MB_OK|MB_ICONSTOP "A pasta ${FOLDER} tem o que o instalador do TrueDiv não pôs ali: ${ITEM}$\r$\n$\r$\nContinuar apagaria isso. Nada foi alterado: guarde em outro lugar e tente de novo." /SD IDOK
    SetErrorLevel ${TD_EXIT_CONTENT}
    Quit
  ${EndIf}
!macroend

; Antes de qualquer arquivo ser tocado: pasta conferida, app e motor fechados. Nunca espera uma resposta no modo silencioso.
!macro truedivPrepare
  !insertmacro truedivCheckFolder
  StrCpy $R1 0
  Call ${TD_UN}truedivSweepAll
  ${If} $R2 > 0
    ${IfNot} ${isUpdated}
      MessageBox MB_OKCANCEL|MB_ICONEXCLAMATION "$(appRunning)" /SD IDOK IDOK truedivDoClose
      Quit
    ${EndIf}
    truedivDoClose:
    DetailPrint "$(appClosing)"
    Call ${TD_UN}truedivClose
    ${If} $R2 > 0
      MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "$(appCannotBeClosed)" /SD IDCANCEL IDRETRY truedivDoClose
      SetErrorLevel ${TD_EXIT_RUNNING}
      Quit
    ${EndIf}
  ${EndIf}
!macroend

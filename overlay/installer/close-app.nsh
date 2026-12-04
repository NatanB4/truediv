; Close this installation's TrueDiv app and engine before touching files, and verify the program folder.
; Included by installer.nsh. The same functions run in the uninstaller with the `un.` prefix.
;
; The electron-builder default uses PowerShell and force-closes immediately. If company policy blocks PowerShell,
; it sees only TrueDiv.exe and leaves truediv-engine.exe in the folder. The Windows API checks each executable's full path,
; leaving other installations and test copies alone. Request a graceful exit first so the engine can save the current map,
; then force termination once the timeout expires.

!include LogicLib.nsh
!include "${__FILEDIR__}\paths.nsh"
!include "${__FILEDIR__}\folder.nsh"

!define TD_CLOSE_MS 15000 ; Allow the app and engine to exit on their own. The app gives the engine up to 8 s to save (ENGINE_QUIT_MS in main.cjs).
!define TD_KILL_MS 5000 ; Allow terminated processes to disappear from the list, which can take longer on a busy PC.
!define TD_EXIT_ADMIN 3 ; Administrator privileges required
!define TD_EXIT_FOLDER 4 ; The folder holds player data
!define TD_EXIT_RUNNING 5 ; The app could not be closed
!define TD_EXIT_CONTENT 6 ; The folder slated for deletion contains files the installer did not place there

!macro TRUEDIV_FUNCTIONS UN

; $R0 is the full executable path. $R1 selects count only (0), request close (1), or terminate (2). $R2 returns the count still running.
Function ${UN}truedivSweep
  Push $0 ; Process snapshot
  Push $1 ; PROCESSENTRY32W
  Push $2 ; More processes?
  Push $3 ; pid
  Push $4 ; Executable name
  Push $5 ; Open process handle
  Push $6 ; Process executable path
  Push $7
  Push $8
  Push $9 ; Window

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
      ; Terminate (0x1), query (0x1000), and wait (0x100000). Without terminate permission, only query and wait.
      System::Call 'kernel32::OpenProcess(i 0x101001, i 0, i r3) p .r5'
      ${If} $5 = 0
        System::Call 'kernel32::OpenProcess(i 0x101000, i 0, i r3) p .r5'
      ${EndIf}
      ${If} $5 <> 0
        StrCpy $7 ${NSIS_MAX_STRLEN}
        System::Call 'kernel32::QueryFullProcessImageNameW(p r5, i 0, w .r6, *i r7 r7) i .r8'
        ; Match file identity regardless of path spelling (short name, .., UNC, or junction).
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
          ; 258 (WAIT_TIMEOUT) means the process is still running.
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

; Apply $R1 as above to the app and engine. Return the combined count in $R2.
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

; Wait up to $R3 ms for all processes to exit. Return the count still running in $R2.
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

; Close the app and engine. Return the count that could not be closed in $R2.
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
    ; Terminate both if still running. The real app's engine exits with it because Node puts the child in a Windows job.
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

  ; Disable the Install button when the data folder is selected.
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

; Check whether $INSTDIR is the data folder and, on uninstall, whether it contains anything the installer did not place there.
; On failure, exit with the corresponding code before making changes.
!macro truedivCheckFolder
  ; Hidden electron-builder option that deletes the entire data folder. The installer and uninstaller look for it differently.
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

; ITEM is the first entry in FOLDER that does not belong to the program, or "" if there is none.
!macro truedivRefuse ITEM FOLDER
  ${If} "${ITEM}" != ""
    MessageBox MB_OK|MB_ICONSTOP "A pasta ${FOLDER} tem o que o instalador do TrueDiv não pôs ali: ${ITEM}$\r$\n$\r$\nContinuar apagaria isso. Nada foi alterado: guarde em outro lugar e tente de novo." /SD IDOK
    SetErrorLevel ${TD_EXIT_CONTENT}
    Quit
  ${EndIf}
!macroend

; Verify the folder and close the app and engine before touching any files. Silent mode never waits for a response.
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

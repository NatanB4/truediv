; Exercise only the close-app.nsh functions. Runs silently without administrator privileges or installation and writes results to TD_OUT.
Unicode true
RequestExecutionLevel user
SilentInstall silent
Name "truediv-close-app-check"
OutFile "${OUT}"
!define PRODUCT_FILENAME "TrueDiv"
!include "${SOURCE}"

Section
  ReadEnvStr $INSTDIR TD_DIR
  ReadEnvStr $9 TD_OUT
  FileOpen $8 "$9" w
  Call truedivDataFolder
  FileWrite $8 "dados=$R2$\r$\n"
  StrCpy $R0 $INSTDIR
  Call truedivContent
  ${If} $R2 != ""
    StrCpy $R2 1
  ${Else}
    StrCpy $R2 0
  ${EndIf}
  FileWrite $8 "outros=$R2$\r$\n"
  ReadEnvStr $7 TD_PATH
  ${If} $7 != ""
    Push $7
    Call truedivComplete
    Pop $6
    FileWrite $8 "completo=$6$\r$\n"
    Push $7
    Call truedivFull
    Pop $6
    FileWrite $8 "inteiro=$6$\r$\n"
    Push $7
    Call truedivParent
    Pop $6
    FileWrite $8 "cima=$6$\r$\n"
    Push $7
    Call truedivKey
    Pop $6
    FileWrite $8 "chave=$6$\r$\n"
  ${EndIf}
  StrCpy $R1 0
  Call truedivSweepAll
  FileWrite $8 "antes=$R2$\r$\n"
  ReadEnvStr $7 TD_CLOSE
  ${If} $7 == "1"
    System::Call 'kernel32::GetTickCount() i .r6'
    Call truedivClose
    FileWrite $8 "depois=$R2$\r$\n"
    System::Call 'kernel32::GetTickCount() i .r5'
    IntOp $5 $5 - $6
    FileWrite $8 "ms=$5$\r$\n"
  ${EndIf}
  FileClose $8
SectionEnd

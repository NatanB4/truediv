; Resolve folder identity across different path spellings (short names, .., UNC, the \\?\ prefix, and junctions). This protects player
; data because updating or uninstalling deletes the whole program folder. Included by close-app.nsh.

!macro TRUEDIV_PATHS UN

; Check whether the path on the stack is complete ("X:", "X:\...", or "\\server\..."). Return 1 or 0 on the stack. For other forms
; ("C:Users", "\x", "x"), Windows uses the working directory, which the installer changes via SetOutPath. NSIS strips forward slashes
; from "C:/Users/x". A device path (\\.\) is not a program folder.
Function ${UN}truedivComplete
  Exch $0
  Push $1
  Push $2
  StrCpy $1 $0 4
  StrCpy $2 $0 1 2
  ${If} $1 == "\\.\"
    StrCpy $0 0
  ${ElseIf} $1 == "\\?\"
    StrCpy $0 1
  ${Else}
    StrCpy $1 $0 2
    ${If} $1 == "\\"
      ${If} $2 == ""
      ${OrIf} $2 == "\"
        StrCpy $0 0
      ${Else}
        StrCpy $0 1
      ${EndIf}
    ${Else}
      StrCpy $1 $0 1 1
      ${If} $1 != ":"
        StrCpy $0 0
      ${ElseIf} $2 == ""
      ${OrIf} $2 == "\"
        StrCpy $0 1
      ${Else}
        StrCpy $0 0
      ${EndIf}
    ${EndIf}
  ${EndIf}
  Pop $2
  Pop $1
  Exch $0
FunctionEnd

; Normalize the full path on the stack to backslashes with no . or .. components. Remove \\?\ first because it disables Windows normalization.
; Leave incomplete paths and drive roots such as "X:" unchanged. Windows would otherwise use the current directory on that drive.
Function ${UN}truedivFull
  Exch $0
  Push $1
  StrCpy $1 $0 8
  ${If} $1 == "\\?\UNC\"
    StrCpy $0 $0 "" 8
    StrCpy $0 "\\$0"
  ${Else}
    StrCpy $1 $0 4
    ${If} $1 == "\\?\"
      StrCpy $0 $0 "" 4
    ${EndIf}
  ${EndIf}
  Push $0
  Call ${UN}truedivComplete
  Pop $1
  ${If} $1 = 1
    StrLen $1 $0
    ${If} $1 > 2
      StrCpy $1 ""
      System::Call 'kernel32::GetFullPathNameW(w r0, i ${NSIS_MAX_STRLEN}, w .r1, p 0) i'
      ${If} $1 != ""
        StrCpy $0 $1
      ${EndIf}
    ${EndIf}
    ; Remove the trailing backslash.
    StrCpy $1 $0 1 -1
    ${If} $1 == "\"
      StrCpy $0 $0 -1
    ${EndIf}
  ${EndIf}
  Pop $1
  Exch $0
FunctionEnd

; Replace the path on the stack with its parent. Leave roots (X: or \\server\share) unchanged.
Function ${UN}truedivParent
  Exch $0
  Push $1
  Push $2
  Push $3
  StrLen $1 $0
  ${DoWhile} $1 > 0
    IntOp $1 $1 - 1
    StrCpy $2 $0 1 $1
    ${If} $2 == "\"
      StrCpy $2 $0 2
      ${If} $2 == "\\"
        ; A network path must still contain \\server\share.
        StrCpy $3 1
        ${Do}
          IntOp $3 $3 + 1
          StrCpy $2 $0 1 $3
          ${If} $2 == "\"
          ${OrIf} $2 == ""
            ${ExitDo}
          ${EndIf}
        ${Loop}
        ${If} $3 < $1
          StrCpy $0 $0 $1
        ${EndIf}
      ${Else}
        StrCpy $0 $0 $1
      ${EndIf}
      ${ExitDo}
    ${EndIf}
  ${Loop}
  Pop $3
  Pop $2
  Pop $1
  Exch $0
FunctionEnd

; Return the identity of the file or folder on the stack using the volume and file number. For missing paths, use the nearest
; existing ancestor's identity and the remaining path. Two paths to the same entry have the same key.
Function ${UN}truedivKey
  Exch $0 ; Path
  Push $1 ; Missing portion of the path
  Push $2 ; Open handle
  Push $3
  Push $4
  Push $5
  Push $0
  Call ${UN}truedivFull
  Pop $0
  StrCpy $1 ""
  Push $0
  Call ${UN}truedivComplete
  Pop $2
  ${DoWhile} $2 = 1
    StrCpy $5 $0
    StrLen $2 $0
    ${If} $2 = 2
      StrCpy $5 "$0\" ; "C:" on its own would refer to the current directory on that drive.
    ${EndIf}
    ; Request no access and share all modes, including directory handles (0x02000000). Follow junctions to their targets.
    System::Call 'kernel32::CreateFileW(w r5, i 0, i 7, p 0, i 3, i 0x02000000, p 0) p .r2'
    ${If} $2 <> -1
      System::Alloc 52 ; BY_HANDLE_FILE_INFORMATION
      Pop $3
      System::Call 'kernel32::GetFileInformationByHandle(p r2, p r3) i .r4'
      System::Call '*$3(i, i, i, i, i, i, i, i .r5, i, i, i, i .r4, i .r0)'
      System::Free $3
      System::Call 'kernel32::CloseHandle(p r2)'
      StrCpy $0 "$5-$4-$0$1"
      ${ExitDo}
    ${EndIf}
    Push $0
    Call ${UN}truedivParent
    Pop $2
    ${If} $2 == $0
      StrCpy $0 "$0$1" ; If even the drive does not exist, compare the path strings.
      ${ExitDo}
    ${EndIf}
    StrLen $3 $2
    StrCpy $3 $0 "" $3
    StrCpy $1 "$3$1"
    StrCpy $0 $2
    StrCpy $2 1
  ${Loop}
  Pop $5
  Pop $4
  Pop $3
  Pop $2
  Pop $1
  Exch $0
FunctionEnd

; Return the resolved path on the stack, following intermediate junctions so parent traversal follows the actual location.
Function ${UN}truedivReal
  Exch $0
  Push $1
  Push $2
  Push $3
  Push $0
  Call ${UN}truedivFull
  Pop $0
  StrCpy $1 ""
  StrCpy $3 $0
  ${Do}
    System::Call 'kernel32::CreateFileW(w r3, i 0, i 7, p 0, i 3, i 0x02000000, p 0) p .r2'
    ${If} $2 <> -1
      System::Call 'kernel32::GetFinalPathNameByHandleW(p r2, w .r0, i ${NSIS_MAX_STRLEN}, i 0) i .r3'
      System::Call 'kernel32::CloseHandle(p r2)'
      ${If} $3 > 0
        Push "$0$1"
        Call ${UN}truedivFull
        Pop $0
      ${EndIf}
      ${ExitDo}
    ${EndIf}
    Push $3
    Call ${UN}truedivParent
    Pop $2
    ${If} $2 == $3
      ${ExitDo}
    ${EndIf}
    StrLen $1 $2
    StrCpy $1 $0 "" $1
    StrCpy $3 $2
  ${Loop}
  Pop $3
  Pop $2
  Pop $1
  Exch $0
FunctionEnd

; Return 1 in $R2 if $R0 equals or is inside $R1, or 0 otherwise. Walk up from $R0 and compare each folder's identity.
Function ${UN}truedivInside
  Push $0
  Push $1
  Push $2
  StrCpy $R2 0
  Push $R1
  Call ${UN}truedivKey
  Pop $1
  Push $R0
  Call ${UN}truedivReal
  Pop $0
  ${Do}
    Push $0
    Call ${UN}truedivKey
    Pop $2
    ${If} $2 == $1
      StrCpy $R2 1
      ${ExitDo}
    ${EndIf}
    Push $0
    Call ${UN}truedivParent
    Pop $2
    ${If} $2 == $0
    ${OrIf} $2 == ""
      ${ExitDo}
    ${EndIf}
    StrCpy $0 $2
  ${Loop}
  Pop $2
  Pop $1
  Pop $0
FunctionEnd

; Check whether $R0 overlaps the data folder (%APPDATA%\TrueDiv) or is incomplete. Updating or uninstalling after installing there
; would delete the database and screenshots. Return 1 or 0 in $R2. The environment variable stays the same in all-users mode
; while the NSIS $APPDATA value changes.
Function ${UN}truedivMixed
  Push $0
  Push $R0
  Push $R1
  Push $R0
  Call ${UN}truedivComplete
  Pop $R2
  ${If} $R2 = 0
    StrCpy $R2 1
  ${Else}
    StrCpy $R2 0
    ReadEnvStr $0 APPDATA
    ${If} $0 != ""
      StrCpy $R1 "$0\TrueDiv"
      Call ${UN}truedivInside
      ${If} $R2 = 0
        StrCpy $0 $R0
        StrCpy $R0 $R1
        StrCpy $R1 $0
        Call ${UN}truedivInside
      ${EndIf}
    ${EndIf}
  ${EndIf}
  Pop $R1
  Pop $R0
  Pop $0
FunctionEnd

; Same check for the program folder ($INSTDIR).
Function ${UN}truedivDataFolder
  Push $R0
  StrCpy $R0 $INSTDIR
  Call ${UN}truedivMixed
  Pop $R0
FunctionEnd

!macroend

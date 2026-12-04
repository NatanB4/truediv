; Check that the program folder contains only entries placed by the installer. Updating and uninstalling delete the entire folder,
; so any unrelated entry (database, screenshots, repository clone, or other file) blocks the operation. Included by close-app.nsh.
;
; These are the allowed names in the root, resources, and engine folders. check-package.cjs rejects builds with other package entries.
; Deeper entries use resources\files.txt, generated at build time and shipped with the package. Older installations without the list
; are checked only for known data file names.

!macro TRUEDIV_KNOWN NAME
  ${If} $1 == "${NAME}"
    StrCpy $3 1
  ${EndIf}
!macroend

; Set $3 to 1 if the file at $5 is in the list.
!macro TRUEDIV_IN_LIST
  StrCpy $4 $5 "" $R5
  StrCpy $4 "$\n$4$\r"
  System::Call 'msvcrt::wcsstr(p R4, w r4) p .r4 ? c'
  ${If} $4 <> 0
    StrCpy $3 1
  ${EndIf}
!macroend

; .dll and .pak names vary with the Electron version. Use the list when present, or accept the extensions alone for older builds
; and remnants of previous installations without a list.
!macro TRUEDIV_BY_EXTENSION
  ${If} $R4 = 0
    StrCpy $3 1
  ${Else}
    !insertmacro TRUEDIV_IN_LIST
  ${EndIf}
!macroend

!macro TRUEDIV_FOLDER UN

; $R0 is the folder. $R1 is its level (root, locales, resources, engine, or deep). $R4 is the loaded list (0 if absent). $R5 is the
; start of the relative path. Return the path of the first entry that does not belong to the program in $R2, or "".
Function ${UN}truedivScan
  Push $0 ; Search handle
  Push $1 ; Name
  Push $2 ; Attributes
  Push $3 ; For a file, 1 if it belongs to the program. For a folder, its level.
  Push $4
  Push $5 ; Path
  StrCpy $R2 ""
  FindFirst $0 $1 "$R0\*.*"
  ${If} $1 == ""
    StrCpy $R2 $R0 ; Exists but cannot be read
  ${EndIf}
  ${DoWhile} $1 != ""
    ${If} $1 != "."
    ${AndIf} $1 != ".."
      StrCpy $5 "$R0\$1"
      StrCpy $3 ""
      System::Call 'kernel32::GetFileAttributesW(w r5) i .r2'
      IntOp $4 $2 & 0x10
      ${If} $2 = -1
        Nop ; Unreadable entries do not belong to the program
      ${ElseIf} $4 <> 0
        ; Directory reparse point (0x400). Deleting its contents would reach the target.
        IntOp $4 $2 & 0x400
        ${If} $4 = 0
          ${If} $R1 == "deep"
            StrCpy $3 "deep"
          ${ElseIf} $R1 == "root"
            ${If} $1 == "resources"
            ${OrIf} $1 == "locales"
              StrCpy $3 $1
            ${EndIf}
          ${ElseIf} $R1 == "resources"
            ${If} $1 == "engine"
              StrCpy $3 "engine"
            ${ElseIf} $1 == "licenses"
              StrCpy $3 "deep"
            ${EndIf}
          ${ElseIf} $R1 == "engine"
          ${AndIf} $1 == "_internal"
            StrCpy $3 "deep"
          ${EndIf}
        ${EndIf}
        ${If} $3 != ""
          Push $R0
          Push $R1
          StrCpy $R0 $5
          StrCpy $R1 $3
          Call ${UN}truedivScan
          Pop $R1
          Pop $R0
          ${If} $R2 != ""
            ${ExitDo}
          ${EndIf}
        ${EndIf}
      ${Else}
        Call ${UN}truedivOurs
      ${EndIf}
      ${If} $3 == ""
        StrCpy $R2 $5
        ${ExitDo}
      ${EndIf}
    ${EndIf}
    FindNext $0 $1
  ${Loop}
  FindClose $0
  Pop $5
  Pop $4
  Pop $3
  Pop $2
  Pop $1
  Pop $0
FunctionEnd

; Set $3 to 1 if file $1 (path $5) at level $R1 belongs to the program.
Function ${UN}truedivOurs
  Push $4
  StrCpy $4 $1 4 -4
  ; Entries Windows itself places in folders
  !insertmacro TRUEDIV_KNOWN "desktop.ini"
  !insertmacro TRUEDIV_KNOWN "Thumbs.db"
  ${If} $3 = 1
    Nop
  ${ElseIf} $R1 == "root"
    ${If} $4 == ".dll"
    ${OrIf} $4 == ".pak"
      !insertmacro TRUEDIV_BY_EXTENSION
    ${EndIf}
    !insertmacro TRUEDIV_KNOWN "${PRODUCT_FILENAME}.exe"
    !insertmacro TRUEDIV_KNOWN "Uninstall ${PRODUCT_FILENAME}.exe"
    !insertmacro TRUEDIV_KNOWN "uninstallerIcon.ico"
    !insertmacro TRUEDIV_KNOWN "icudtl.dat"
    !insertmacro TRUEDIV_KNOWN "snapshot_blob.bin"
    !insertmacro TRUEDIV_KNOWN "v8_context_snapshot.bin"
    !insertmacro TRUEDIV_KNOWN "vk_swiftshader_icd.json"
    !insertmacro TRUEDIV_KNOWN "LICENSE.electron.txt"
    !insertmacro TRUEDIV_KNOWN "LICENSES.chromium.html"
    !insertmacro TRUEDIV_KNOWN "debug.log" ; Written by Chromium
  ${ElseIf} $R1 == "locales"
    ${If} $4 == ".pak"
      !insertmacro TRUEDIV_BY_EXTENSION
    ${EndIf}
  ${ElseIf} $R1 == "resources"
    !insertmacro TRUEDIV_KNOWN "app.asar"
    !insertmacro TRUEDIV_KNOWN "elevate.exe"
    !insertmacro TRUEDIV_KNOWN "app-update.yml"
    !insertmacro TRUEDIV_KNOWN "files.txt"
  ${ElseIf} $R1 == "engine"
    !insertmacro TRUEDIV_KNOWN "truediv-engine.exe"
  ${ElseIf} $R4 <> 0
    !insertmacro TRUEDIV_IN_LIST
  ${Else}
    StrCpy $3 1
    ${If} $1 == "window.json"
    ${OrIf} $1 == "Client.txt"
    ${OrIf} $4 == "-wal"
    ${OrIf} $4 == "-shm"
      StrCpy $3 ""
    ${EndIf}
    StrCpy $4 $1 3 -3
    ${If} $4 == ".db"
      StrCpy $3 ""
    ${EndIf}
    StrCpy $4 $1 10
    ${If} $4 == "truediv.db"
      StrCpy $3 ""
    ${EndIf}
  ${EndIf}
  Pop $4
FunctionEnd

; Return the first entry under $R0 that the installer did not place there in $R2, or "" if there is none or the folder does not exist.
Function ${UN}truedivContent
  Push $0
  Push $1
  Push $2
  Push $R0
  Push $R1
  Push $R4
  Push $R5
  StrCpy $R2 ""
  Push $R0
  Call ${UN}truedivFull
  Pop $R0
  StrLen $0 $R0
  IntOp $R5 $0 + 1
  StrCpy $1 $R0
  ${If} $0 = 2
    StrCpy $1 "$R0\"
  ${EndIf}
  System::Call 'kernel32::GetFileAttributesW(w r1) i .r0'
  IntOp $1 $0 & 0x10
  ${If} $0 <> -1
  ${AndIf} $1 <> 0
    ; Load the full package list into memory (UTF-16, one line per file).
    StrCpy $R4 0
    StrCpy $1 "$R0\resources\files.txt"
    System::Call 'kernel32::CreateFileW(w r1, i 0x80000000, i 7, p 0, i 3, i 0, p 0) p .r0'
    ${If} $0 <> -1
      System::Call 'kernel32::GetFileSize(p r0, p 0) i .r1'
      ${If} $1 > 0
      ${AndIf} $1 < 8000000
        IntOp $2 $1 + 2
        System::Alloc $2
        Pop $R4
        System::Call 'kernel32::ReadFile(p r0, p R4, i r1, *i .r2, p 0) i'
        ; The last line is a *. If it is missing, treat the list as absent because it may have been truncated or emptied by a power failure.
        StrCpy $2 "$\n*$\r"
        System::Call 'msvcrt::wcsstr(p R4, w r2) p .r2 ? c'
        ${If} $2 = 0
          System::Free $R4
          StrCpy $R4 0
        ${EndIf}
      ${EndIf}
      System::Call 'kernel32::CloseHandle(p r0)'
    ${EndIf}
    StrCpy $R1 "root"
    Call ${UN}truedivScan
    ${If} $R4 <> 0
      System::Free $R4
    ${EndIf}
  ${EndIf}
  Pop $R5
  Pop $R4
  Pop $R1
  Pop $R0
  Pop $2
  Pop $1
  Pop $0
FunctionEnd

!macroend

; Installer only: the registered version's folder.
!macro TRUEDIV_REGISTERED_FOLDER

; Return "" in $R2 if $R0 can be deleted. Otherwise return the folder itself if it is the data folder or is not a full path,
; or return the first entry that does not belong to the program.
Function truedivUnsafe
  Call truedivMixed
  ${If} $R2 = 1
    StrCpy $R2 $R0
  ${Else}
    Call truedivContent
  ${EndIf}
FunctionEnd

; Replace the command line on the stack with the text within the first pair of quotes (or ""), as uninstallOldVersion reads it.
Function truedivQuoted
  Exch $0
  Push $1
  Push $2
  StrCpy $1 0
  ${Do}
    StrCpy $2 $0 1 $1
    IntOp $1 $1 + 1
    ${If} $2 == '"'
    ${OrIf} $2 == ""
      ${ExitDo}
    ${EndIf}
  ${Loop}
  StrCpy $0 $0 "" $1 ; Reached the end without a closing quote. Return "".
  StrCpy $1 0
  ${Do}
    StrCpy $2 $0 1 $1
    ${If} $2 == '"'
    ${OrIf} $2 == ""
      ${ExitDo}
    ${EndIf}
    IntOp $1 $1 + 1
  ${Loop}
  StrCpy $0 $0 $1
  Pop $2
  Pop $1
  Exch $0
FunctionEnd

!macroend

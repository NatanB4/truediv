; O que há na pasta do programa: só o que o instalador pôs? Atualizar e desinstalar apagam a pasta inteira, então o que não é do
; programa (o banco, as capturas, o clone do repositório, um arquivo qualquer) impede. Incluído por close-app.nsh.
;
; Os nomes da raiz, de resources e de engine são estes (o check-package.cjs para o build se o pacote tiver outro). Daí para dentro,
; vale a lista que vai no pacote (resources\files.txt, feita no build); uma instalação antiga, sem a lista, só é conferida pelo nome
; dos arquivos de dados.

!macro TRUEDIV_KNOWN NAME
  ${If} $1 == "${NAME}"
    StrCpy $3 1
  ${EndIf}
!macroend

; O arquivo de caminho $5 está na lista? Põe 1 em $3 se estiver.
!macro TRUEDIV_IN_LIST
  StrCpy $4 $5 "" $R5
  StrCpy $4 "$\n$4$\r"
  System::Call 'msvcrt::wcsstr(p R4, w r4) p .r4 ? c'
  ${If} $4 <> 0
    StrCpy $3 1
  ${EndIf}
!macroend

; .dll e .pak, que mudam de nome entre versões do Electron: com a lista, só os que estão nela; sem a lista (build antigo, sobra de uma
; instalação), vale a extensão.
!macro TRUEDIV_BY_EXTENSION
  ${If} $R4 = 0
    StrCpy $3 1
  ${Else}
    !insertmacro TRUEDIV_IN_LIST
  ${EndIf}
!macroend

!macro TRUEDIV_FOLDER UN

; $R0: pasta. $R1: o nível dela (root, locales, resources, engine ou deep). $R4: a lista na memória (0 se não há). $R5: onde começa o
; caminho relativo. Devolve em $R2 o caminho do primeiro item que não é do programa, ou "".
Function ${UN}truedivScan
  Push $0 ; busca
  Push $1 ; nome
  Push $2 ; atributos
  Push $3 ; arquivo: 1 se é do programa; pasta: o nível dela
  Push $4
  Push $5 ; caminho
  StrCpy $R2 ""
  FindFirst $0 $1 "$R0\*.*"
  ${If} $1 == ""
    StrCpy $R2 $R0 ; existe, mas não dá para ler
  ${EndIf}
  ${DoWhile} $1 != ""
    ${If} $1 != "."
    ${AndIf} $1 != ".."
      StrCpy $5 "$R0\$1"
      StrCpy $3 ""
      System::Call 'kernel32::GetFileAttributesW(w r5) i .r2'
      IntOp $4 $2 & 0x10
      ${If} $2 = -1
        Nop ; não dá para ler: não é do programa
      ${ElseIf} $4 <> 0
        ; atalho de pasta (0x400): apagar por dentro dele chegaria ao destino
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

; O arquivo $1 (caminho $5), no nível $R1, é do programa? Põe 1 em $3 se for.
Function ${UN}truedivOurs
  Push $4
  StrCpy $4 $1 4 -4
  ; o que o próprio Windows põe em qualquer pasta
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
    !insertmacro TRUEDIV_KNOWN "debug.log" ; o Chromium escreve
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

; Devolve em $R2 o caminho do primeiro item da pasta $R0 que o instalador não pôs ("" se não há nenhum, ou se ela não existe).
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
    ; a lista do pacote inteira na memória (UTF-16, uma linha por arquivo)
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
        ; a última linha é um *: sem ela, a lista está cortada ou zerada (queda de energia) e é como se não houvesse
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

; Só no instalador: a pasta da versão registrada.
!macro TRUEDIV_REGISTERED_FOLDER

; A pasta $R0 pode ser apagada? Devolve em $R2 "" se pode; se não, o porquê: a própria pasta (dos dados, ou caminho que não é completo)
; ou o primeiro item que não é do programa.
Function truedivUnsafe
  Call truedivMixed
  ${If} $R2 = 1
    StrCpy $R2 $R0
  ${Else}
    Call truedivContent
  ${EndIf}
FunctionEnd

; Linha de comando na pilha → o que está entre as primeiras aspas ("" se não há), como o uninstallOldVersion lê.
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
  StrCpy $0 $0 "" $1 ; sem aspas, passou do fim: ""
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

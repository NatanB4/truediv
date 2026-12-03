; Caminhos: de que pasta se fala, escrita de qualquer jeito (nome curto, .., UNC, prefixo \\?\, junção). É a proteção dos dados
; do jogador: atualizar ou desinstalar apaga a pasta do programa inteira. Incluído por close-app.nsh.

!macro TRUEDIV_PATHS UN

; O caminho na pilha é completo ("X:", "X:\..." ou "\\servidor\...")? Devolve 1 ou 0 na pilha. Fora disso ("C:Users", "\x", "x"), o
; Windows completaria com a pasta atual do processo, que o próprio instalador troca (SetOutPath). O NSIS tira as barras normais de
; "C:/Users/x". Prefixo de dispositivo (\\.\) não é pasta de programa.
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

; Caminho inteiro, com \ e sem . nem .., na pilha (entra e sai). O prefixo \\?\ sai antes: com ele o Windows não normaliza.
; O que não é completo sai como entrou, e "X:" (a raiz do disco) também: o Windows daria a pasta atual do disco.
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
    ; sem a barra do fim
    StrCpy $1 $0 1 -1
    ${If} $1 == "\"
      StrCpy $0 $0 -1
    ${EndIf}
  ${EndIf}
  Pop $1
  Exch $0
FunctionEnd

; Caminho na pilha → a pasta de cima. A raiz (X: ou \\servidor\pasta) não tem: sai a mesma.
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
        ; de rede: o que sobra ainda precisa ter \\servidor\pasta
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

; Identidade do arquivo ou pasta na pilha: disco e número do arquivo. O que ainda não existe leva a identidade da pasta de
; cima mais próxima que existe, e o resto do caminho. Dois caminhos da mesma coisa têm a mesma chave.
Function ${UN}truedivKey
  Exch $0 ; caminho
  Push $1 ; resto que não existe
  Push $2 ; aberto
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
      StrCpy $5 "$0\" ; "C:" sozinho seria a pasta atual do disco
    ${EndIf}
    ; sem pedir acesso nenhum, compartilhando tudo, pasta inclusive (0x02000000); junção leva ao destino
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
      StrCpy $0 "$0$1" ; nada existe, nem o disco: compara o texto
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

; Caminho real na pilha: com as junções do meio resolvidas, para subir de pasta em pasta pelo lugar de verdade.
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

; $R0 está dentro de $R1, ou é a mesma pasta? Devolve 1 ou 0 em $R2. Sobe de $R0 comparando a identidade de cada pasta.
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

; A pasta $R0 se mistura com a dos dados (%APPDATA%\TrueDiv), ou não é um caminho completo? Instalar ali e depois atualizar ou
; desinstalar apagaria o banco e as capturas. Devolve 1 ou 0 em $R2. A variável de ambiente não muda com o modo "todos os
; usuários" (o $APPDATA do NSIS muda).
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

; O mesmo, com a pasta do programa ($INSTDIR).
Function ${UN}truedivDataFolder
  Push $R0
  StrCpy $R0 $INSTDIR
  Call ${UN}truedivMixed
  Pop $R0
FunctionEnd

!macroend

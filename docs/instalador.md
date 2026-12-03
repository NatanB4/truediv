# Instalação e build para Windows

O instalador por usuário leva o overlay Electron e o motor Python empacotado com PyInstaller. Consulte o README para a instalação, a primeira leitura e a política de retenção.

Para gerar o pacote em um clone com Node e Python instalados, rode `npm ci` em `overlay/` e depois `./tools/build_installer.ps1` no PowerShell na raiz. O instalador fica em `overlay/release/`.

A primeira execução usa os exemplares de dígitos, o catálogo e os ícones versionados em `data/`. O motor completa os modelos e catálogos auxiliares de `seed/data/` e verifica o manifesto SHA-256. A atualização mantém os dados do jogador na pasta de dados do usuário do Windows. Consulte `overlay/THIRD_PARTY.md` para as origens dos recursos distribuídos.

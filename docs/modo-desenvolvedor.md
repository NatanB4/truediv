# Modo desenvolvedor

Adicionamos o modo desenvolvedor para o dono do TrueDiv validar o leitor em partidas reais. Ele pode comparar o loot que pegou com os itens e valores que o TrueDiv mostrou, sem interromper a partida para fazer um relato.

O modo vem desligado. Só a variável de ambiente `TRUEDIV_DEV_RECORDS` o ativa. Enquanto estiver ligado, o overlay e a dashboard mostram “Modo desenvolvedor: gravando leituras”. Na inicialização, o motor registra apenas o nome da pasta no log.

Cada volta do mapa com uma leitura da grade gera uma pasta com `grid.png` e `reading.json`. A imagem contém só a grade do inventário usada pelo leitor. O JSON guarda versão, idioma, resolução do jogo, mapa e seed, horário em UTC, itens e células, células omitidas, base, loot, custo, lucro, sinais de confiança e avisos. O registro nunca inclui print da tela inteira, caminhos, nome de usuário do Windows, conta, personagem, linhas do `Client.txt` ou chat. Sem uma grade de retorno lida, não há imagem para registrar.

O modo desenvolvedor guarda seus registros na máquina. Quando você confirma um relato, abrir o formulário público envia os campos exibidos ao GitHub antes de você enviar a issue. Você anexa a imagem por conta própria.

As voltas recentes têm prévias locais mesmo com o modo desenvolvedor desligado. A pasta de prévias guarda até 300 registros ou 500 MB, o que atingir primeiro. Os relatórios confirmados ficam em outra pasta até você apagá-los.

| Instalação | Prévias | Relatórios salvos |
| --- | --- | --- |
| Instalador do Windows | `%APPDATA%\TrueDiv\data\reading-records\` | `%APPDATA%\TrueDiv\reports\` |
| Pelo código-fonte | `data/reading-records/` | `data/reports/` |

Para apagar prévias ou relatórios, feche o TrueDiv, abra a pasta correspondente e exclua as pastas `rr-…` que quiser remover. Ao reabrir o TrueDiv, as voltas cujas prévias foram apagadas ficam sem o botão de relato no histórico.

Excluir uma sessão também apaga as prévias de leitura dela. Se algum arquivo estiver bloqueado, a dashboard mostra quantas prévias faltam e o TrueDiv tenta novamente. Para apagar relatórios salvos ou cópias do modo desenvolvedor, use as pastas correspondentes. Quando uma volta é recuperada, a prévia combina a grade original com as células confirmadas pela leitura seguinte.

Feche o TrueDiv e defina a variável no PowerShell antes de iniciar o app. Escolha uma pasta separada em um disco local, fora das pastas de prévias e de relatórios.

```powershell
$env:TRUEDIV_DEV_RECORDS = 'C:\TrueDiv-Leituras'
```

No mesmo PowerShell, execute o `TrueDiv.exe` da sua instalação. Pelo código-fonte, entre em `overlay/` e rode `npm start`. Para desligar, feche o app, rode `Remove-Item Env:TRUEDIV_DEV_RECORDS` e volte a abrir o TrueDiv.

O modo mantém até 300 registros ou 500 MB, o que atingir primeiro. Para apagá-los, feche o TrueDiv e exclua as pastas de registro `rr-…` da pasta escolhida. Se registros de uma versão anterior preencherem a pasta, mova-os para outra pasta para retomar a gravação. Se dedicou a pasta a esse modo, pode apagar a pasta inteira.

[English](README.md) | Português | [日本語](README.ja.md)

# TrueDiv

Tracker gratuito e local de **loot e lucro por mapa** para **Path of Exile 2**, no Windows. Ele lê o inventário pela
tela antes e depois do mapa e mostra o que entrou, quanto vale e quanto sobrou depois do custo de entrada.

> **Este produto não é afiliado à Grinding Gear Games nem endossado por ela de nenhuma forma.**
> This product isn't affiliated with or endorsed by Grinding Gear Games in any way.

> **Antes de usar:** o jogo tem regras para aplicativos de terceiros, e o TrueDiv não foi avaliado nem aprovado pela
> Grinding Gear Games (GGG). Leia [O que ele não faz](#o-que-ele-não-faz) e [Risco](#risco) e decida. O risco é seu.

## O que ele faz

- **Loot por mapa:** compara a grade do inventário antes de entrar com a da volta ao Refúgio.
- **Lucro:** valor do loot menos o custo de entrada da estratégia que você cadastrou, com o custo das tábuas dividido pelos usos.
- **Mapas, tempo e mortes** pelo `Client.txt`. Voltar à mesma instância é reentrada: o custo não é cobrado de novo.
- **Div/h** no mapa e na sessão, e estatísticas por sessão, mapa e liga.
- **Overlay** sobre o jogo e **dashboard** com histórico, drops, custos e configurações.
- **Na dúvida, avisa.** Único que o leitor não identifica fica a confirmar, e item sem cotação fica **fora da soma** em
  vez de valer zero.

## O que ele não faz

- **Não lê nem altera a memória do jogo, não injeta código e não muda arquivos do jogo.** Do processo, ele só pergunta
  ao Windows se ainda está aberto e se a janela está em foco.
- **Não usa sua conta:** não pede login, senha, cookie de sessão nem acesso à API da conta.
- **Não move o mouse, não clica e não joga por você.** A única tecla que ele pode enviar é a do inventário, descrita
  abaixo, e ela vem desligada.
- **Não lê a área de transferência** nesta versão.

O que ele lê no seu PC:

| Fonte | Para quê |
|---|---|
| `Client.txt`, só leitura | entrada e saída de mapa, tempo e morte. O TrueDiv usa linhas de área, carregamento, morte e conexão ao servidor de login |
| Tela, só a área da grade do inventário | os itens. No Refúgio, com o jogo em foco, essa área é conferida cerca de 10 vezes por segundo, para notar quando você abre o inventário |
| Registro do Windows e pastas comuns, só leitura | achar o `Client.txt`. Você também pode escolher o arquivo à mão |

### A exceção: tecla do inventário

**Vem desligada.** Sem ela, o TrueDiv só lê o inventário quando **você** o abre.

Se você confirmar a tecla nas Configurações, o TrueDiv passa a **enviá-la sozinho** na volta do mapa ao Refúgio: uma
vez para abrir o inventário e outra para fechar o que ele abriu. Só com o jogo em foco e sem essa tecla nem um
modificador pressionado. Se o inventário já estiver aberto, nada é enviado. Só aceita letra, número ou F1 a F12.

Se o inventário não puder ser confirmado depois do envio da tecla em duas voltas de mapa, o TrueDiv pausa o envio
automático. Abra o inventário para uma leitura passiva ou confirme a tecla nas Configurações para retomar.

Mudanças de cena no Refúgio não interrompem a leitura da volta. Se o TrueDiv reler o histórico do
`Client.txt` depois de ver a grade durante a captura, a volta fica sem leitura. A próxima leitura
completa no Refúgio serve de base para o próximo mapa.

### Risco

- **Tecla automática:** as regras da GGG não permitem tecla enviada automaticamente, e usar pode levar ao encerramento
  da sua conta. O app mostra esse aviso antes de ligar.
- **Leitura de tela e de log:** também há regras da GGG sobre isso. O TrueDiv confere a área do inventário
  repetidamente no Refúgio, sem uma tecla sua a cada vez. Não afirmamos que isso seja permitido.
- **O risco perante as regras da GGG é de quem usa.**

## Privacidade e rede

A leitura, o histórico e os cálculos acontecem **no seu PC**. O leitor funciona sem internet; as cotações dependem dela.

### O que fica gravado

No app instalado, em `%APPDATA%\TrueDiv`. Rodando do código, o motor grava em `data/`, dentro do clone.

- **Capturas:** a imagem da grade lida na volta do mapa fica em disco e, por padrão, **guardada sem prazo**. Em
  Configurações › Dados dá para escolher um prazo ou apagar. A proteção das capturas, ligada por padrão, impede que o
  prazo e a exclusão de sessão as apaguem: desligue-a se quiser que apaguem.
- **Banco:** guarda o histórico dos mapas e as contagens do inventário usadas na revisão de pilhas. Para uma pilha
  pendente, informe a quantidade em cada célula mostrada, da base ou da volta do mapa. Depois de confirmar todas as
  contagens do item, só o aumento entra no loot. Excluir a sessão também remove os dados de revisão do banco.
  O banco não é criptografado.
- **Desinstalar não apaga** `%APPDATA%\TrueDiv`. Apague a pasta você mesmo se quiser.
- **Relatório de problema:** um arquivo que você gera e confere. O app não o envia a ninguém. O log de captura registra
  o nome do executável em primeiro plano no início e no fim da espera pelo foco, sem caminho nem título da janela.
  Quando a leitura da grade excede o prazo, o log registra a contagem de quadros, a visibilidade da grade, se apareceu uma caixa de informações e o resultado da checagem da tecla de fechar na última tentativa. O diagnóstico guarda apenas contagens, indicadores e o motivo associado à tecla de fechar.

### O que vai à rede

Conexões feitas pelo código do TrueDiv:

| Quando | Para onde | O que vai |
|---|---|---|
| Ao abrir e a cada 15 min | servidor de preços do TrueDiv | pedido de ligas, cotações e preço comunitário da liga escolhida |
| Ao abrir e de tempos em tempos | servidor do TrueDiv, `pathofexile.com` (dados públicos do site de trocas), `web.poecdn.com`, `repoe-fork.github.io` e `cdn.poe2db.tw` | pedido de catálogos e de ícones que faltam |
| Só se o servidor não trouxer a faixa de preço das moedas | `web.poecdn.com` e `repoe-fork.github.io` | pedido público do histórico de trocas e dos nomes |
| Só quando você sugere um preço | servidor do TrueDiv | item, preço, tipo da sugestão, liga e um id aleatório desta instalação |
| Só com o envio de rótulos **ligado**, e só do item que você rotular | servidor do TrueDiv | recorte da célula em 64×64 pixels, item, quantidade, versão do catálogo, resolução, origem da leitura e o id aleatório |

- **Catálogo oficial de moedas:** ícones que faltam e falhas ao baixar o catálogo têm novas tentativas depois de 5, 15 e
  60 minutos e, depois, uma vez por dia. A mesma atualização baixa do RePoE os ícones de Prospero's Coin que faltarem.
  Downloads de catálogos e ícones só seguem redirecionamentos por HTTPS para o
  servidor original. Os PNGs baixados para bases, gemas, moedas e únicos têm limite de 1024 pixels por lado.
- **Envio de rótulos: opcional e desligado por padrão.** Só liga com o seu aceite e desliga quando você quiser. Nunca vai
  o print inteiro, nome de conta ou de personagem. O que já foi enviado fica no servidor.
- **Endereço IP:** todo servidor vê o IP de quem se conecta. Nos rótulos, o TrueDiv usa contadores por rede em memória
  para limitar envios e nunca grava o IP em disco. Na sugestão de preço, ele grava um código derivado do IP (HMAC),
  que vale por 14 dias, para cada rede contar um voto.
- **Sem rede:** defina `TRUEDIV_PRICE_FEED_URL=off` antes de abrir. O app usa só o que já está em cache.
- **Biblioteca de terceiros:** o leitor de únicos usa o ONNX Runtime, da Microsoft. O TrueDiv desativa a telemetria
  do ONNX Runtime antes de criar a primeira sessão do leitor quando a biblioteca oferece essa opção.
- **Aviso de atualização:** a mesma consulta à lista de ligas no servidor de preços (`/leagues.json`) pode informar a versão mais recente do TrueDiv em `latest_app`. O app não faz uma consulta extra. Você pode abrir a página de versões no navegador.
  Se um índice de ligas inválido deixar a lista vazia, o servidor envia `Cache-Control: no-store` para que a próxima consulta possa receber a lista corrigida.

## Requisitos

- Windows 10 ou 11 de 64 bits (x64). Reserve 3 GB livres para a instalação.
- No Windows N, instale o Media Feature Pack pelos Recursos opcionais.
- Path of Exile 2 com o `Client.txt` acessível e o inventário visível, na posição normal. A grade é calibrada em
  1920×1080 e ajustada pela altura da janela. A contagem das pilhas é validada com a janela do jogo em 1080, 1440 e
  2160 pixels de altura. Em outras alturas, a contagem das pilhas pode sair estimada.
- Interface em português (Brasil), inglês e japonês. O japonês ainda não foi revisado por um falante nativo.

## Instalação

Baixe o instalador na [última release](https://github.com/NatanB4/truediv/releases/latest).

- Instala **por usuário**, sem pedir administrador numa instalação nova, e deixa escolher a pasta.
- O instalador **não tem assinatura de código**: o Windows pode mostrar "O Windows protegeu o computador". Baixe só da
  página de releases deste repositório.
- O app não se atualiza sozinho. O mesmo instalador atualiza por cima e mantém seus dados.

## Primeira abertura

1. O TrueDiv copia o catálogo e os modelos do leitor para a pasta de dados. Em um disco lento, isso pode levar vários minutos.
2. Ele procura o `Client.txt`. Se não achar, a dashboard mostra como escolher o arquivo.
3. **Confirme a sua liga.** Cada liga é uma economia; sem confirmar, o lucro não sai como firme. Se o servidor retirar a liga de uma lista não vazia,
   novos mapas ficam sem liga válida até você escolher uma. Mapas fechados conservam os valores e a liga gravados.
4. Se quiser descontar o custo de entrada, cadastre a estratégia.
5. No Refúgio, abra o inventário com **o mouse fora dos itens** e **a busca vazia**. Essa leitura é a **base**.
6. Faça o mapa, volte ao Refúgio e abra o inventário de novo. O loot é a volta menos a base.

Se você entrar em uma área não classificada durante um mapa, o TrueDiv mostra a volta como pendente e o loot daquela entrada fica
incompleto. A próxima leitura em um Refúgio reconhecido serve apenas como base para a próxima entrada.

Ícones novos de itens passam a valer no Refúgio, depois da leitura da volta. Quando o TrueDiv avisar que baixou ícones
novos, abra o inventário no Refúgio para uma leitura nova antes da próxima entrada.

## O que significam firme, `~` e `?`

| Marca no lucro | Significado |
|---|---|
| sem marca | **Firme:** o que entrou na conta foi lido e tem preço firme (por exemplo, preço fixo ou cotação com faixa de até ±15%). Um mapa em andamento ainda pode mudar |
| `~` antes do número | **Estimado:** parte do valor é estimativa ou ficou fora da soma. Ex.: item sem preço, único sem nome, preço com faixa larga, cotação de lançamento sem faixa conhecida enquanto a liga tem preços parciais ou aguarda a primeira tabela completa, liga não confirmada, aviso que você descartou |
| `?` depois do número | **Incompleto:** falta valor que não dá para estimar. Ex.: item não lido, inventário não lido antes do mapa ou na volta |

No Div/h provisório, `~` é de 5 a 10 minutos de mapa, e `—` é tempo curto demais.

"Firme" quer dizer que o TrueDiv não viu nada a conferir. **Não é garantia:** o leitor pode trocar um item por outro
parecido sem perceber.

## Solução de problemas

- Ao sair da conta dentro de um mapa, o TrueDiv detecta o próximo login. Se a próxima leitura do inventário acontecer no Refúgio ou em uma Cidade antes de você voltar à mesma instância, o TrueDiv mantém a leitura pendente até confirmar o personagem. Entrar primeiro em outro mapa deixa a entrada interrompida sem leitura. Uma leitura atual do inventário pode servir de base para esse próximo mapa enquanto o TrueDiv continua acompanhando o jogo.
- Após reiniciar o jogo, voltar à mesma instância do mapa na mesma liga em até 30 minutos do fechamento continua o registro desse mapa com um único custo. A próxima leitura de volta usa a base recente do inventário se você voltar direto à instância e as imagens das moedas continuarem as mesmas. Passar por outra área ou aplicar uma atualização dessas imagens descarta a base salva.

### Client.txt ou liga ausente

- **Epic Games ou instalação personalizada.** Na Biblioteca do Inicializador da Epic Games, abra o menu do jogo, escolha **Gerenciar** e abra a pasta de instalação. Se instalou em outro local, abra a pasta que escolheu. No TrueDiv, clique em **Escolher arquivo** e selecione `logs\Client.txt` nessa pasta. Abra o Path of Exile 2 uma vez se o arquivo ainda não existir. [Suporte da Epic Games](https://www.epicgames.com/help/c-32735058/c-36403860/a13310297?lang=en-US)
- **Liga.** Sua liga aparece no seletor assim que a fonte de preços a listar. Não escolha outra liga para começar. Se ela aparecer enquanto você usa o TrueDiv, o aviso abre o seletor de ligas.

### O Windows bloqueia o app ou o motor não abre

- **Windows N.** Abra as Configurações do Windows, pesquise por **Recursos opcionais**, adicione o **Media Feature Pack** e reinicie o Windows antes de abrir o TrueDiv novamente. [Instruções da Microsoft para Windows 10 e 11 N](https://support.microsoft.com/en-us/windows/experience/platform-variants/media-feature-pack-list-for-windows-n-editions)
- **SmartScreen, Controle Inteligente de Aplicativos e antivírus.** O instalador e os executáveis não têm assinatura de código. Faça o download na página oficial de releases. Se o SmartScreen exibir um aviso e oferecer **Mais informações → Executar assim mesmo**, confira a origem do arquivo antes de prosseguir. O Controle Inteligente de Aplicativos do Windows 11 pode bloquear um app sem assinatura e não oferece exceção por aplicativo. Se o antivírus colocar um arquivo em quarentena, consulte o histórico de proteção e informe ao fornecedor se suspeitar de um falso positivo. [Releases do TrueDiv](https://github.com/NatanB4/truediv/releases/latest), [Guia de proteção de aplicativos e navegador da Microsoft](https://support.microsoft.com/en-gb/windows/security/windows-security/app-browser-control-in-the-windows-security-app), [Perguntas sobre o Controle Inteligente de Aplicativos](https://support.microsoft.com/en-gb/windows/security/threat-malware-protection/smart-app-control-frequently-asked-questions)

### Recuperar o banco ou reparar os dados do app

Se o banco não abrir, estiver ausente ou tiver 0 bytes com cópias disponíveis, use o aviso de recuperação ou **Configurações → Cópias de segurança**. Ao fazer a troca, o TrueDiv guarda o arquivo anterior com um nome datado. Se o banco for de uma versão mais nova do TrueDiv, o aviso oferece o link para a versão mais recente.

Para usar o terminal:

Feche o TrueDiv. Nos exemplos abaixo, substitua `C:\Apps\TrueDiv` pela pasta de instalação e mantenha as aspas.
Execute a linha da operação que você precisa. Por padrão, os comandos usam `%APPDATA%\TrueDiv`. Para outra pasta de dados,
acrescente `--user-data-dir "D:\TrueDiv Data"` com o caminho absoluto.

- `db-status` verifica o banco e lista as cópias restauráveis.
- `restore` restaura a cópia compatível mais recente. Você pode passar o nome do arquivo para escolher outra cópia.
- `new-db` guarda o banco atual e prepara um banco vazio para a próxima abertura.
- `repair` verifica e repara o catálogo, os ícones e os modelos que vêm com o app na pasta de dados.

**Prompt de Comando (cmd.exe)**

```bat
"C:\Apps\TrueDiv\resources\engine\truediv-engine.exe" db-status
"C:\Apps\TrueDiv\resources\engine\truediv-engine.exe" restore
"C:\Apps\TrueDiv\resources\engine\truediv-engine.exe" new-db
"C:\Apps\TrueDiv\resources\engine\truediv-engine.exe" repair
```

**PowerShell**

```powershell
& 'C:\Apps\TrueDiv\resources\engine\truediv-engine.exe' db-status
& 'C:\Apps\TrueDiv\resources\engine\truediv-engine.exe' restore
& 'C:\Apps\TrueDiv\resources\engine\truediv-engine.exe' new-db
& 'C:\Apps\TrueDiv\resources\engine\truediv-engine.exe' repair
```

## Limites conhecidos

- **O leitor erra.** Casos difíceis: ícones quase iguais, cor de essência, nível de gema em algarismo romano, célula
  esmaecida ou coberta por uma caixa de texto, e alguns únicos.
- **Meta interna do leitor:** 99% de acerto nas células com itens do catálogo. O TrueDiv ainda erra itens e não publica uma taxa garantida.
- **Equipamento normal, mágico e raro não tem cotação** aqui. Têm: moedas e outros itens de troca, únicos, tábuas e
  gemas de valor.
- **Só o inventário conta.** O que for vendido ou guardado antes da leitura da volta não aparece. Passar pela cidade
  entre as leituras, ou mexer no inventário sem que ele leia, pode deixar o mapa incompleto.
- **O preço é uma cotação**, não o valor de uma venda. O servidor coleta por padrão a cada hora e pode ficar atrasado
  ou fora do ar.
- **Idioma do jogo:** as frases de morte só foram confirmadas em registro real em português e inglês. Nos outros
  idiomas, a contagem de mortes pode falhar.
- **Não verificados:** HDR, filtros de cor, tela cheia exclusiva, vários monitores e cada resolução em jogo real.
- **Instalar, atualizar e desinstalar** ainda não foram testados de ponta a ponta numa máquina limpa.
- **O overlay não aparece em capturas de tela**, de propósito. Para permitir, defina `TRUEDIV_ALLOW_CAPTURE=1` antes de
  abrir.

## Rodar do código

Precisa de Windows, [Python](https://www.python.org/) 3.12 ou mais novo e [Node.js](https://nodejs.org/) 22. A `.venv`
fica na raiz do clone.

```powershell
git clone https://github.com/NatanB4/truediv truediv
cd truediv
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
cd overlay
npm ci
npm start
```

Para ver a interface com dados simulados, sem o jogo, em `overlay/`:

```powershell
$env:TRUEDIV_DEMO = '1'; npm start
Remove-Item Env:TRUEDIV_DEMO    # volta ao modo normal
```

## Testar

Na raiz:

```powershell
.venv\Scripts\python -m pip install -r requirements-feed.txt -r requirements-dev.txt
.venv\Scripts\python -m ruff check .
.venv\Scripts\python -m pytest -m "not timing"
```

Em `overlay/`:

```powershell
npm run format:check
npm run lint
npm test
npm run build
```

Os testes com dados opcionais indicam o motivo quando são pulados.

## Leitor de baú offline

Na raiz do repositório, com o ambiente Python ativo, use uma imagem salva do
baú ou um recorte da grade e o catálogo local. Defina `tab` como `normal` (12×12)
ou `quad` (24×24). Pilhas ficam pendentes quando a quantidade não é corroborada.

```python
from pathlib import Path

from truediv.catalog import LocalCatalog
from truediv.stash_reader import StashReader
from truediv.vision import InventoryReader

coins = InventoryReader(LocalCatalog(Path("data/cache")))
result = StashReader(coins, tab="normal").read("stash.png")
print(result.to_dict())
```

## Contribuir

Veja [CONTRIBUTING.md](CONTRIBUTING.md) e o [código de conduta](CODE_OF_CONDUCT.md). Falha de segurança: siga o
[SECURITY.md](SECURITY.md), nunca uma issue pública. **Não publique `Client.txt`, banco de dados nem print sem recorte.**

## Doações

O TrueDiv é gratuito. Doar é opcional e **não dá nada em troca**: nenhuma função, prioridade, suporte ou vantagem.

## Créditos

- **[poe.ninja](https://poe.ninja)**: fonte das cotações, coletadas pelo servidor do projeto.
- **[poe2scout](https://poe2scout.com)**: pesquisado como fonte de preço. Esta versão não consulta os dados dele.
- **[RePoE](https://repoe-fork.github.io/poe2)**, **[PoE2DB](https://poe2db.tw)** e dados públicos de
  `pathofexile.com`: nomes e ícones do catálogo.
- Fontes, ícones e bibliotecas da interface: `overlay/THIRD_PARTY.md`.

Path of Exile, seus nomes, ícones e artes pertencem à Grinding Gear Games. TrueDiv é um projeto de fã.

## Feito com IA

O TrueDiv é *vibe coded*. Agentes de IA escreveram o código, e o dono tomou as decisões de produto.
A IA tech lead coordenou quem implementava e quem revisava. O dono definiu o que o app
poderia fazer no jogo, os critérios de aceite e quando uma mudança podia entrar. A validação
incluiu testes no código a integrar, medições cegas do leitor e uma auditoria da cópia pública.
[Como o TrueDiv foi feito](docs/como-foi-feito.md)

## Licença

GPL-3.0-or-later. Consulte [LICENSE](LICENSE), a permissão adicional em `LICENSE-EXCEPTION` e os [créditos de terceiros](overlay/THIRD_PARTY.md).

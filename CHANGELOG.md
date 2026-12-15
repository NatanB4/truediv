# Changelog

## v1.1.18

- Se o jogo fechar dentro de um mapa e você voltar logo à mesma instância, sem passar por outra área, o TrueDiv mantém a leitura feita na entrada para contar o loot do mapa. / If the game closes while you’re in a Map and you go straight back to the same instance shortly after, without entering another area, TrueDiv keeps your entry reading so that Map’s loot counts.
- Se o inventário não estabilizar durante a leitura da volta, o log de captura usado em relatos de problemas registra quantos quadros foram verificados, se havia uma descrição de item na tela e se o TrueDiv fechou o inventário. Imagens e títulos de janelas ficam de fora. / If your Inventory doesn’t settle during the return reading, the capture log used for problem reports records how many frames were checked, whether a tooltip was showing, and whether TrueDiv closed the Inventory. Images and window titles are left out.
- O log de captura registra o fim da espera pela janela do jogo em UTC, o mesmo fuso horário do restante do log. / The capture log records when the wait for the game window ends in UTC, the same time zone as the rest of the log.
- Esta versão não altera o banco de dados. / The database stays the same in this version.

## v1.1.17

- O TrueDiv reconhece a Moeda de Prospero, do Assassino, como equipamento. A moeda não deixa mais a leitura do inventário incompleta e nunca conta como loot. / TrueDiv now recognises Prospero's Coin, the Assassin’s coin, as equipment. The coin no longer leaves your Inventory reading incomplete and never counts as loot.
- Uma mudança de cena dentro do Refúgio não interrompe mais a leitura da volta. Só entrar em outra área cancela essa leitura. / A scene change inside your Hideout no longer interrupts the return reading. Only entering another area cancels it.
- Enquanto a leitura da volta aguarda você voltar à janela do jogo, o TrueDiv anota no log de captura usado em relatos de problemas apenas o nome do programa em primeiro plano. O título da janela fica de fora. / While the return reading waits for you to switch back to the game, TrueDiv records only the name of the program in front in the capture log used for problem reports. Window titles are left out.
- O aplicativo instalado vem sem ferramentas de desenvolvedor e sem menu do aplicativo. Os downloads só seguem redirecionamentos por HTTPS para sites aprovados. O TrueDiv recusa imagens de ícones grandes demais e desativa a telemetria do ONNX Runtime. / The installed app has no developer tools or app menu. Downloads follow redirects only over HTTPS to approved hosts. TrueDiv rejects oversized icon images and turns off ONNX Runtime telemetry.
- Quem usa a versão 1.1.16 mantém o mesmo banco de dados. Se você vem da 1.1.15, o TrueDiv faz uma cópia antes de aplicar a atualização de banco da 1.1.16. A 1.1.15 não abre o banco atualizado. / If you use version 1.1.16, you keep your current database. If you’re coming from 1.1.15, TrueDiv makes a backup before applying the 1.1.16 database update. Version 1.1.15 can’t open the updated database.

## v1.1.16

- A versão 1.1.16 atualiza o banco local para o esquema 19 e faz uma cópia antes. A 1.1.15 e as versões anteriores não abrem o banco atualizado. Se você voltar para uma delas, o TrueDiv mostra como restaurar a cópia, sem os mapas registrados depois da atualização. O banco atual fica guardado e nunca é apagado. / Version 1.1.16 updates your local database to schema 19 and backs it up first. Version 1.1.15 and earlier cannot open the updated database. If you go back to one of them, TrueDiv shows how to restore that backup, without the maps recorded after the update. The current database is kept and never deleted.

- Ao revisar uma pilha, informe quantas unidades há em cada célula mostrada antes da entrada no mapa ou na volta. Depois de confirmar todas as células do item, só o aumento entra no loot. Mover, dividir ou juntar uma pilha não cria loot. / When reviewing a stack, enter how many units are in each cell shown from before entering the map or on return. Once all cells for the item are confirmed, only the increase counts as loot. Moving, splitting or merging stacks adds no loot.
- As revisões já gravadas mantêm seus valores. Uma revisão que estava pendente antes da atualização pede quantas unidades entram no loot. O valor informado aparece, mas o ganho fica sem confirmação e o mapa fica fora do Div/h. / Saved reviews keep their values. A review that was pending before the update asks how many units to add to loot. The value you enter is shown, but the gain stays unverified and the map stays out of Divine Orbs per hour.
- Voltar à mesma instância do mapa, na mesma liga, em até 30 minutos depois de fechar o jogo continua o mesmo registro, com um único custo de mapa. A entrada interrompida pelo fechamento fica sem leitura. / Re-entering the same map instance in the same league within 30 minutes of closing the game continues the same run with one map cost. The entry cut short by the exit stays unread.
- Depois de sair da conta dentro de um mapa e entrar de novo, o TrueDiv segura a leitura do inventário no Refúgio ou na Cidade até a mesma instância do mapa confirmar o personagem. Se você entrar primeiro em outro mapa, a entrada interrompida fica sem leitura. / After you log out inside a map and log back in, TrueDiv holds the Hideout or Town inventory reading until the same map instance confirms the character. If you enter a different map first, the interrupted entry stays unread.
- Ícones novos de itens passam a valer no Refúgio, depois da leitura da volta. Um aviso pede uma nova leitura do inventário, sem esconder a revelação do loot. / New item icons take effect in the Hideout after the return reading. A notice asks for a new inventory reading while the loot reveal stays visible.
- Falhas ao buscar o catálogo oficial de moedas têm novas tentativas próprias, separadas das tentativas de baixar ícones que faltam. / Official currency catalog failures retry on their own schedule, separate from retries for missing icons.
- A aba de drops por mapa (F6) marca com `~` as quantidades e os valores que incluem mapas com contagens de pilhas estimadas. O mapa também aparece como estimado quando a contagem dos itens consumidos usa uma leitura estimada. / Map Drops (F6) marks quantities and values with `~` when they include maps with estimated stack counts. A map is also marked as estimated when its consumed item counts use an estimated reading.
- A contagem das pilhas é validada com a janela do jogo em 1080, 1440 e 2160 pixels de altura. Em outras alturas, o lucro calculado com essas contagens aparece como estimado (~). / Stack counts are validated with the game window at 1080, 1440 and 2160 pixels high. At other heights, profit calculated from those counts is marked as estimated (~).
- O reparo de dados recusa caminhos que apontam para a pasta de instalação do TrueDiv, mesmo quando usam outro nome para a mesma pasta. / Data repair refuses paths that point to the TrueDiv installation folder, including other names for the same folder.

## v1.1.15

- A versão 1.1.15 atualiza o formato do banco de dados. O TrueDiv faz um backup antes da atualização e nunca apaga o arquivo do banco. Para voltar à versão 1.1.14, restaure o backup feito antes da atualização. Isso descarta os mapas registrados desde então. / Version 1.1.15 updates the database format. TrueDiv makes a backup first and never deletes the database file. Going back to 1.1.14 requires restoring the backup from before the update. This discards maps recorded since then.
- Se o banco não abrir, restaure a cópia mais recente ou confirme a criação de um banco vazio no aviso do painel ou em Configurações → Cópias de segurança. O arquivo anterior é guardado com data. Para bancos de versões mais novas, o aviso oferece o link da versão mais recente e só permite restaurar uma cópia compatível. / If the database cannot open, restore the latest backup or confirm starting an empty database from the dashboard banner or Settings → Backups. TrueDiv keeps the previous file under a dated name. For databases from newer versions, the banner links to the latest release and offers restore only when a compatible backup exists.
- Se o arquivo estiver ausente ou tiver 0 bytes e houver cópias, o TrueDiv espera sua decisão antes de criar outro banco. / When the database file is missing or zero bytes and backups exist, TrueDiv waits for your choice before creating a new database.
- Quando o motor fica sem resposta, o painel oferece Reiniciar o motor e avisa que um mapa jogado durante a interrupção pode não ter sido registrado. / When the engine stops responding, the dashboard offers Restart engine and explains that a map played during the freeze may be missing.
- O aviso de banco em uso permanece enquanto o bloqueio é detectado. O motor tenta salvar as leituras que ficaram em memória e mantém incompletos os mapas cuja volta não pôde confirmar. / A database lock warning stays visible while the lock is detected. The engine retries saving readings held in memory and keeps maps incomplete when it could not verify the return.
- O diagnóstico de um banco possivelmente corrompido preserva o arquivo byte por byte. Na abertura, o TrueDiv remove arquivos temporários de restauração abandonados quando confirma que o processo responsável terminou e avisa sobre a interrupção. / Diagnosis preserves the bytes of a possibly corrupt database. At startup, TrueDiv removes stale restore staging files with a confirmed dead owner and reports the interruption.
- As confirmações de exclusão de sessões e capturas são anunciadas como grupos na própria tela. / Screen readers identify session and capture deletion confirmations as inline groups.

- Depois de viajar entre Refúgios, abra o inventário antes do próximo mapa para registrar uma nova base. Isso evita contar como drops itens de outro personagem ou de uma troca durante a visita. / After travelling between Hideouts, open your inventory before the next map to record a new baseline. This prevents items from another character or a trade during the visit from being counted as drops.
- Se o TrueDiv enviar a tecla do inventário em duas voltas de mapa sem confirmar o inventário, ele pausa o envio e avisa uma vez. A leitura passiva ou a confirmação da tecla nas configurações reativa o envio. / If TrueDiv sends the inventory key on two map returns without confirming the inventory, it pauses keypresses and tells you once. A passive read or confirming the key in Settings resumes automatic keypresses.
- Se o inventário for lido em um tamanho de grade ainda não validado, o lucro calculado com essas quantidades aparece como estimado (~). / When the inventory is read at an unvalidated grid size, profit calculated from those counts is marked as estimated (~).
- Ao iniciar, o TrueDiv consulta até 8 MB do fim do Client.txt para recuperar a última área registrada mesmo após longos períodos sem mudar de área. / At startup, TrueDiv checks up to 8 MB at the end of Client.txt to recover the last logged area after long periods without changing areas.
- O TrueDiv avisa quando há uma versão mais recente, usando a lista de ligas do servidor de preços. Você pode abrir a release no navegador ou dispensar o aviso até sair uma versão posterior. / TrueDiv checks the existing price-server league list for newer versions. Open the release in your browser or dismiss that version’s notice.
- O seletor orienta a esperar pela sua liga. Quando o servidor lista uma liga nova, o aviso abre o seletor para você decidir se quer trocar. / The league picker explains when your league will appear. When the price server lists a new league, the notice opens the picker so you can decide whether to switch.
- Se a sincronização de ícones do trade2 falhar, o TrueDiv tenta de novo em intervalos de 5, 15 e 60 minutos, antes de voltar à frequência diária. Novos ícones podem ser reconhecidos entre mapas com o app aberto. / A failed trade2 art sync retries after delays of 5, 15 and 60 minutes before returning to the daily schedule. New icons can be recognized between maps while the app stays open.
- Os comandos de recuperação usam a pasta de dados do usuário mesmo quando executados em outra pasta. O aviso do banco mostra comandos para o Prompt de Comando e o PowerShell. / Recovery commands use the user data folder when run from any working directory. The database message includes commands for Command Prompt and PowerShell.
- No Windows N, o erro por falta dos componentes de mídia orienta a instalar o Media Feature Pack. / When Windows media components are missing, TrueDiv explains how to install the Media Feature Pack.
- A cópia inicial recebe cinco minutos antes que o TrueDiv a considere sem resposta. As próximas aberturas mantêm o limite normal. / First-run data copying gets five minutes before TrueDiv reports a timeout. Later starts use the regular limit.
- Os guias nos três idiomas explicam os requisitos, os avisos do Windows e do antivírus, a recuperação e a escolha manual do Client.txt. A busca agora inclui a pasta padrão do Path of Exile 2 na Epic Games. / All three README editions cover requirements, Windows and antivirus warnings, recovery and selecting Client.txt manually. Discovery now checks Epic Games’ default Path of Exile 2 folder.

- O TrueDiv ainda não detecta a troca de personagem quando você sai da conta dentro de um mapa. Para trocar, saia da conta no Refúgio ou abra o inventário no Refúgio do novo personagem antes do próximo mapa. / TrueDiv does not yet detect character switches when you log out inside a map. Log out from the Hideout when switching characters, or open the inventory in the new character’s Hideout before entering the next map.
- Reiniciar o jogo dentro de um mapa e entrar de novo no mesmo mapa registra dois mapas e desconta o custo duas vezes. Isso já acontecia na versão 1.1.14. / Restarting the game inside a map and re-entering the same map counts two maps and charges the map cost twice. This behavior also occurred in 1.1.14.

- Se uma captura for retomada sem que a grade aberta pelo TrueDiv esteja visível, ela termina por tempo limite sem enviar outra tecla. / If a capture resumes and TrueDiv’s inventory grid is no longer visible, the capture times out without sending another key.

## v1.1.14

- Na revisão de uma pilha, digite um número inteiro de 1 a 9999. Algarismos de largura inteira, como １２, também são aceitos. Um valor fora da faixa é recusado com uma mensagem. Antes, a revisão aceitava quantidades muito grandes. / When reviewing a stack, enter a whole number from 1 to 9999. You can also use full-width digits such as １２. A value outside that range is refused with a message. Previously, review accepted very large counts.
- Ao confirmar uma célula na revisão, você passa a ver o item confirmado no lugar de “Quantidade a confirmar”. / Once you confirm a cell in review, it shows the item you confirmed in place of “Quantity to confirm”.
- Ao escolher a base de um mapa, você vê “Valor desconhecido” no lugar de 0,00 se algum item daquela leitura estiver sem preço. / When choosing a baseline for a map, you see “Unknown value” in place of 0.00 if any item in that inventory reading has no price.
- Ao restaurar a base automática de um mapa, a opção de desfazer a escolha anterior sai da tela. / After you reset a map’s baseline, the option to undo your earlier baseline choice disappears.
- Se você estiver offline e não houver preços salvos, o aviso informa que os preços estão indisponíveis. Corrigimos a concordância no plural. Quando um item sai do inventário, a mascote comenta a mudança sem presumir que você consumiu o item. / If you’re offline and have no saved prices, the status says prices are unavailable. We fixed plural wording. When an item leaves your inventory, the mascot describes the change without assuming you used it up.

## v1.1.13

- Se um dígito estiver difícil de ler, o TrueDiv envia a célula para revisão. Isso vale para números pequenos ou apagados, inclusive em pilhas maiores. Na revisão, você vê o item reconhecido com a quantidade em branco. A pilha fica fora dos totais até você confirmar a quantidade. / If a digit is hard to read, TrueDiv sends the cell to review. This covers small or dimmed counts, including those on larger stacks. Review shows the recognized item with its count left blank. The stack stays out of your totals until you confirm the count.
- Quando só um lote do item tem uma faixa de preços ampla, o aviso mostra a quantidade e a faixa de preços desse lote. Antes, mostrava uma média da pilha inteira. / When only one lot of an item has a wide price range, the warning shows that lot’s quantity and price range. Previously it showed an average for the whole stack.
- O mapa fica pendente até a revisão de todas as pilhas pendentes do mesmo item. Preços com dados salvos explicitamente vazios ou valores positivos sem fonte são marcados como incertos. / A map stays pending until every pending stack of the same item has been reviewed. Prices with explicitly empty saved records or positive values without a source are marked as uncertain.

## v1.1.12

- Na versão 1.1.11, quase todos os itens de troca exibiam “Preço incerto” porque a faixa de preços nesse mercado costuma ser ampla. Agora, a faixa que gera o aviso depende da fonte da cotação. O aviso também aparece quando o preço fica fora da faixa informada ou quando o item é pouco negociado. / In 1.1.11, almost every exchange item showed “Uncertain price” because prices on that market naturally span a wide range. How wide a range triggers the warning now depends on the price source. The warning also appears when the price falls outside the reported range or the item rarely trades.
- Quando você abre um Loot já registrado, o TrueDiv verifica os preços com as novas regras. Os preços que você confirmou na versão 1.1.11 continuam confirmados para a mesma cotação na mesma liga. Itens sem preço ficam fora da contagem de preços confiáveis. / When you view Loot you’ve already recorded, TrueDiv checks its prices using the new rules. Prices you confirmed in 1.1.11 stay confirmed for the same quote in the same league. Items without a price don’t count as reliable.
- No Loot do painel, os cartões dos itens voltaram a se alinhar em linhas e colunas. Nas listas com rolagem, o conteúdo desaparece de forma mais suave nas bordas. / Item cards in dashboard Loot line up in a grid again. The content fades more gently at the edges of scrollable lists.
- No recibo da sessão (F2), o maior drop agora mostra um aviso quando o preço é incerto. Se o item não tiver preço, o recibo indica que ele está sem preço em vez de mostrar 0 Div. / On the session receipt (F2), the biggest drop now shows a warning when its price is uncertain. If the item has no price, the receipt says so instead of showing 0 Div.

## v1.1.11

- As abas Mapas, Estatísticas e Drops e os filtros de sessão e período ficam na mesma linha em qualquer largura de janela. Quando falta espaço, os botões de período dão lugar a um seletor compacto. Só o nome da sessão é abreviado, se for longo. / The Maps, Statistics and Drops tabs share one line with the session and period filters at any window width. When space is tight, the period buttons fold into a compact selector. Only a long session name is shortened.
- Na tabela de drops de cada mapa, o título “Valor por mapa” fica em uma linha e segue o estilo das outras colunas. / In the table showing what drops in each map, the “Value per map” heading stays on one line and matches the other column headings.
- Cada linha de itens obtidos mostra o ícone do item ao lado do nome e da quantidade. Se o item não tiver ícone, aparece um símbolo genérico. / Each line of gained items shows the item’s icon beside its name and quantity. A placeholder appears if the item has no icon.
- No Loot do painel, clique em um item com “Preço incerto” e escolha “Marcar preço como confiável”. O aviso some e os totais deixam de contar esse item entre os de preço incerto. A confirmação vale para aquele preço naquela liga. Se a cotação mudar, o aviso volta. / In dashboard Loot, click an item marked “Uncertain price” and choose “Mark price as reliable”. The warning clears and the totals stop counting that item among those with uncertain prices. Your confirmation covers that exact price in that league. If the quote changes, the warning returns.
- Você pode desfazer a confirmação no próprio item ou na lista em Configurações → Preços & Cotações. Só é possível confirmar itens que já têm preço. Na primeira vez que você abre esta versão, o TrueDiv faz um backup dos dados locais e os atualiza automaticamente. / You can undo a confirmation on the item or in the list under Settings → Prices & Quotes. Only items with a price can be confirmed. The first time you open this version, TrueDiv backs up your local data and updates it automatically.
- O leitor erra menos quando os dígitos são pequenos ou estão escurecidos. Se um dígito não estiver claro, o TrueDiv marca a célula para revisão em vez de mostrar uma quantidade incompleta. / The reader makes fewer mistakes when digits are small or dimmed. If a digit is unclear, TrueDiv flags the cell for review instead of showing a count with a digit missing.

## v1.1.10

- Se o número estiver parcialmente coberto, escurecido ou realçado e não der para ler a quantidade com segurança, o TrueDiv marca a célula para revisão. Assim, o TrueDiv não chuta um número. / If a stack count is partly hidden, dimmed or highlighted and TrueDiv can’t read it with confidence, it flags the cell for review. TrueDiv doesn’t guess a number.
- O TrueDiv reconhece com mais frequência o nível das Pedras-guia e os itens que aparecem só em parte. Se houver dúvida sobre o nível ou o item, a célula fica para revisão. / TrueDiv recognizes Waystone tiers and partly covered items more often. If the tier or item is unclear, it flags the cell for review.
- O leitor confunde menos o Convite de Kulemak com o Fragmento de Esh quando os ícones estão escurecidos ou parcialmente cobertos. / The reader is less likely to confuse Kulemak’s Invitation with Splinter of Esh when their icons are dimmed or partly covered.
- Uma categoria só fica pronta quando tem preços válidos. Assim, o TrueDiv evita trocar cedo demais para a lista de preços da nova liga. / A category is ready only when it has valid prices. This keeps TrueDiv from switching to the new league’s price list too early.

## v1.1.9

- Novos mapas usam apenas preços da nova liga. O TrueDiv registra quantos itens você consumiu para abrir cada mapa, mesmo enquanto eles estão sem preço. Novas sessões deixam de registrar a liga encerrada. / New maps use only the new league’s prices. TrueDiv still records how many items you used to run each map while those items are unpriced. New sessions no longer record the league that ended.
- Nas primeiras horas da liga, é normal aguardar os primeiros preços. O aviso desaparece assim que eles são publicados. Se algumas categorias ainda estiverem carregando, os itens delas aparecem sem preço, nunca com valor zero. Uma falha no serviço de preços tem um aviso próprio. / Waiting for the first prices is normal in the opening hours of a league. The waiting notice clears as soon as those prices are published. If some categories are still loading, their items appear unpriced, never valued at zero. A separate notice tells you if the price service fails.
- Os preços das moedas saem antes dos preços dos itens únicos. No início da liga, cotações sem faixa de preço aparecem como estimativas. Versões do aplicativo que ainda não reconhecem a nova liga continuam mostrando a última lista completa até que todos os preços da nova liga estejam disponíveis. / Currency prices are published before prices for unique items. At league start, quotes without a price range are marked as estimates. App versions that don’t yet support the new league keep showing the last complete price list until the new league’s list is complete.
- Se você entrar em uma área que o TrueDiv ainda não reconhece, o registro fica pendente e o aplicativo mostra o motivo. Não há captura automática nessa área. Mapas, refúgios e cidades continuam funcionando como antes. / If you enter an area TrueDiv doesn’t recognize yet, the run stays pending with a reason. TrueDiv skips automatic capture there. Maps, hideouts and towns work as before.
- O leitor confunde menos o Convite de Kulemak com o Fragmento de Esh e as Costelas Roídas com as Costelas Conservadas. Ele também distingue melhor os níveis das gemas. Em caso de dúvida, marca a célula para revisão. / The reader is less likely to confuse Kulemak’s Invitation with Splinter of Esh, or Gnawed Rib with Preserved Rib. It also does a better job of telling gem levels apart. If the reader is unsure, it flags the cell for review.

## v1.1.8

- Nos Drops de Mapas, itens sem cotação ficam no fim ao ordenar por “Valor por mapa” ou “Fatia do loot”. Em “Aparece em”, itens sem frequência ficam no fim. Em ambos os casos, esses itens mantêm a ordem original. “Outros itens (menos de 3 aparições)” fica sempre após os itens individuais. / In Maps → Drops, unpriced items sort to the bottom by “Value per map” or “Share of loot”. With “Appears in”, items with no known frequency sort to the bottom. In each case, those items keep their original order. “Other items (fewer than 3 appearances)” always follows the individual items.
- Se você ordenar por “Fatia do loot” e mudar para um mapa ou período em que essa coluna desaparece por falta de loot cotado, a lista volta a usar “Valor por mapa”. / If you sort by “Share of loot” and switch to a map or period where that column disappears because there is no priced loot, sorting returns to “Value per map”.
- Em janelas estreitas, os títulos das colunas de Drops passam para a linha seguinte sem se sobrepor. / In narrow windows, Drops column headings wrap onto the next line without overlapping.

## v1.1.7

- Na revisão de Mapas, os avisos listam os itens com preço incerto (variação acima de ±15%), os itens sem cotação, os únicos sem nome e os itens de custo sem cotação. A lista mostra a quantidade afetada e, quando disponível, a faixa de preço por unidade. Depois dos cinco primeiros itens, “Mostrar mais N itens” revela os demais. Mapas antigos sem esses detalhes continuam mostrando só a contagem. / Map reviews now list items with uncertain prices (a price range wider than ±15%), unpriced items, unnamed uniques, and unpriced map cost items. Each entry shows the affected quantity and, when available, the price range per item. After the first five items, “Show N more items” reveals the rest. Older maps with no saved details still show just the count.
- Na lista de loot, cada item com preço incerto tem um ícone e o texto “Preço incerto”. A ajuda de Div/un pode ser aberta pelo teclado e explica que a faixa é expressa em Orbe Divino por unidade. / In the loot list, each item with an uncertain price has an icon and the text “Uncertain price”. You can use the keyboard to open help for Div/unit, which explains that the range is priced in Divine Orbs per item.
- As seções de Mapas ficam uma abaixo da outra em janelas estreitas. Nomes longos de itens continuam na linha seguinte. / The Maps sections stack vertically in narrow windows. Long item names wrap onto the next line.

## v1.1.6

- “Relatar leitura errada” permite revisar a leitura antes de abrir o formulário público pré-preenchido no GitHub. Você anexa a imagem da grade e publica o relato manualmente. / “Report wrong reading” lets you review the reading before opening the prefilled public GitHub form. You attach the grid image and post the report yourself.
- O TrueDiv guarda as prévias das voltas recentes mesmo com o modo desenvolvedor desligado, até atingir 300 registros ou 500 MB, o que vier primeiro. Em “Dados & Diagnóstico”, você vê quantas prévias estão no disco e quanto espaço ocupam. / TrueDiv keeps previews of recent map returns even with developer mode off, up to 300 records or 500 MB, whichever comes first. Data & Diagnostics shows the number of previews on disk and the space they use.
- Adicionamos um modo desenvolvedor oculto para validar o leitor em partidas reais sem interromper o jogo. Ele vem desligado e é ativado por `TRUEDIV_DEV_RECORDS`. / We added a hidden developer mode to validate the reader during real games without interrupting play. It is off by default and enabled through `TRUEDIV_DEV_RECORDS`.

## v1.1.5

- A versão 1.1.5 corrige a falha que fazia o TrueDiv fechar ao iniciar nas versões 1.1.3 e 1.1.4. / Version 1.1.5 fixes the startup crash in versions 1.1.3 and 1.1.4.

## v1.1.4

- “Confirmar a tecla” abre as Configurações direto em “Captura & Jogo”. / “Confirm key” opens Settings directly to “Capture & Game”.
- O botão de confirmação mostra o nome da primeira liga escolhida. O aviso explica que a próxima leitura completa do inventário no Refúgio servirá de base e que o TrueDiv usará as cotações dessa liga quando disponíveis. / The confirmation button names the first league you select. The notice explains that the next complete inventory reading in the Hideout becomes the baseline and that TrueDiv uses prices from that league when available.
- A tela mostra quantos mapas em andamento ficaram fora da conta. Se o banco estiver ocupado durante a consulta, o TrueDiv tenta de novo quando consegue ler o banco. A explicação de “Lucro típico por mapa” agora pode ocupar mais de uma linha. / Statistics shows how many maps are still in progress and excluded from the totals. If the database is busy when TrueDiv requests statistics, it retries once the database is readable again. The explanation under “Typical profit per map” now wraps to show the full text.
- A pergunta sobre a sessão anterior marca o lucro parcial com `?`. A confirmação de exclusão usa o singular quando há um mapa e só menciona mapas quando a sessão tem algum. / The previous-session prompt marks partial profit with `?`. The deletion confirmation uses singular wording for one map and mentions maps only when the session has any.
- Se a base do inventário ficou indisponível após reiniciar o TrueDiv, o overlay explica por que o loot da volta anterior ficou de fora. Divine Orb recuperado após um tooltip mantém a origem da cotação. / If the inventory baseline was unavailable after TrueDiv restarted, the overlay explains why loot from the previous return was left out. Recovered Divine Orb stacks retain their quote source after a tooltip clears.

## v1.1.3

- A janela de mapas ilegíveis deixou de travar no carregamento. Mapas de bancos antigos com campos faltantes aparecem no
  histórico como registros incompletos e ficam fora dos totais e das estatísticas. / The unreadable maps window no longer
  gets stuck loading. Maps with missing fields from older databases appear in history as incomplete records and are
  excluded from totals and statistics.
- O formulário de estratégia mantém a digitação se o salvamento falhar. O preço manual é obrigatório, e `0` é gratuito
  para componentes sem vínculo com o catálogo. / The strategy form keeps your input if saving fails. A manual price is
  required, and `0` is free for components without a catalog link.
- Divisão do tempo e rótulos de estratégia no idioma escolhido, com termos oficiais como Refúgio, Pedra-guia e Tábua. Nomes de itens do catálogo
  em inglês. Em português, o mapa ativo aparece como “em andamento”. / The time breakdown and strategy labels use the
  selected language and official game terms such as Hideout, Waystone and Tablet. Catalog item names stay in English. In Brazilian Portuguese, the active map
  is labeled “em andamento”.
- Os textos da interface e dos guias em japonês passaram por uma revisão de nível nativo. A redação ficou mais natural e a terminologia foi padronizada. /
  A native-level review of the Japanese interface text and guides made the wording more natural and the terminology more consistent.
- O aviso de `Client.txt` ausente ou vazio some quando o arquivo começa a ser lido. / The missing or empty `Client.txt`
  warning clears when TrueDiv starts reading the file.
- “Fazer cópia agora” fica desabilitado e explica o motivo quando o banco não pode ser aberto. / “Back up now” is disabled
  and shows why if the database can’t be opened.
- As configurações mostram a versão do TrueDiv, e a tela de preços avisa quando as atualizações estão desligadas. /
  Settings show the TrueDiv version, and the prices screen explains when price updates are turned off.

## v1.1.2

- O cronômetro para quando o jogo fecha dentro de um mapa. Ao reiniciar o TrueDiv com a mesma instância do jogo ainda
  aberta no mapa, o tempo já jogado é recuperado do `Client.txt`. / The map timer stops when the game closes mid-map.
  Restarting TrueDiv while the same game instance is still running in the map recovers elapsed time from `Client.txt`.
- Colunas faltantes na tabela de mapas de bancos antigos afetados são restauradas na inicialização. / Missing columns
  in the map table of affected older databases are restored at startup.
- Se um tooltip cobrir parte do inventário na volta ao Refúgio, o TrueDiv compara as células visíveis com a leitura feita antes do mapa e mostra o lucro como parcial. As células cobertas ficam fora da conta dessa volta mesmo depois que o inventário fecha. / If a tooltip covers part of the inventory when you return to the Hideout, TrueDiv compares visible cells with the pre-map reading and marks profit as partial. Covered cells stay out of that return’s total even after the inventory closes.
- Português do Brasil e japonês usam termos oficiais do jogo. A busca nas configurações aceita termos antigos e novos,
  e os nomes dos itens seguem o catálogo em inglês. / Brazilian Portuguese and Japanese use official game terminology.
  Settings search accepts old and updated terms, and item names follow the English catalog.
- README público e vários guias em japonês, com revisão por falante nativo ainda pendente. / The public README and
  several guides are available in Japanese, with native-speaker review pending.

## v1.1.1

- Captura confere os ícones de novo antes de ler e espera enquanto eles chegam; sem tempo, guarda a captura e deixa a
  leitura pendente em vez de ignorá-la. / Capture checks the icons again before reading and waits while they arrive;
  if time runs out, it keeps the capture and leaves it pending instead of skipping it.
- Barra de categorias do Loot volta a aparecer em português. / The Loot category bar shows again in Portuguese.
- Categorias, "Único a confirmar" e nomes automáticos de sessão no idioma escolhido; nomes digitados não mudam. /
  Categories, "Unconfirmed unique" and automatic session names in the chosen language; typed names don't change.
- Tabela de Mapas sem rolagem horizontal no tamanho padrão da janela; controles do cabeçalho cabem em janelas menores. /
  Maps table without horizontal scrolling at the default window size; header controls fit in smaller windows.

## v1.1.0

- Overlay, dashboard, falas do Breu e avisos do motor em português (Brasil), inglês e japonês. / Overlay, dashboard,
  Breu's lines and engine messages in Portuguese (Brazil), English and Japanese.
- Quem vem da 1.0.0 continua em português; instalação nova segue o idioma do Windows (português ou japonês) ou abre em
  inglês. / Users coming from 1.0.0 stay in Portuguese; new installs follow the Windows language (Portuguese or
  Japanese) or open in English.
- Breu conduz só a primeira sessão, com a escolha "Só no guia", "Sempre" ou "Nunca"; o guia também roda em texto, sem
  ele. / Breu guides only the first session, with a "Guide only", "Always" or "Never" choice; the guide also runs as
  text, without him.
- Avisos do motor com código estável e parâmetros sem idioma, traduzidos pelo app. / Engine messages with stable codes
  and language-neutral parameters, translated by the app.
- Passo do guia sobre o selo de custo corrigido: o selo é cinza ou âmbar, não verde. / Guide step about the cost badge
  fixed: the badge is gray or amber, not green.

## v1.0.0

Primeira versão pública / Initial public release. GPL-3.0-or-later (`LICENSE`, `LICENSE-EXCEPTION`).

- Loot e lucro por mapa pela leitura da grade do inventário na tela. / Per-map loot and profit from reading the inventory
  grid on screen.
- Mapas, reentradas, tempo e mortes pelo `Client.txt`. / Maps, re-entries, time and deaths from `Client.txt`.
- Custo de entrada por estratégia, com o custo das tábuas dividido pelos usos. / Entry cost per strategy, with tablets split by uses.
- Cotações por liga e preço comunitário opcional. / Quotes per league and optional community prices.
- Marcas firme, `~` e `?` no lucro. / Firm, `~` and `?` marks on profit.
- Overlay, dashboard, sessões, histórico e estatísticas. / Overlay, dashboard, sessions, history and statistics.
- Tecla do inventário, desligada até o jogador confirmar. / Inventory key, off until the player confirms it.
- Envio de rótulos, opcional e desligado por padrão. / Label sharing, optional and off by default.
- Cópias do banco, retenção de capturas e relatório de problema local. / Database backups, capture retention and local
  problem report.
- Instalador de Windows por usuário, sem assinatura. / Per-user Windows installer, unsigned.

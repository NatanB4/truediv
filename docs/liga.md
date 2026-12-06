# Liga e cotações



A liga é a que você escolhe na dashboard ("Liga:" no rodapé, ou o botão do globo do
cabeçalho em janela larga). O TrueDiv nunca escolhe por você:

- **PC novo:** nenhuma liga em uso. Os itens ficam sem cotação (só o Divine Orb vale 1 div) até você escolher, e o mapa
  feito nesse meio tempo nunca aparece como firme. A liga do `catalog.json` que vem com o app não é sugerida.
- **Quem já usava o app:** continua a liga cujas cotações estavam em uso, marcada como "liga não confirmada", e os
  mapas ficam marcados até você confirmar.
- **Escolher e confirmar exigem a lista de ligas do servidor** (a da última vez, em disco, serve). Sem ela, ou com a
  liga fora dela, o app explica o estado. Quando uma lista válida com outras ligas deixa de incluir a liga em uso,
  novos mapas ficam sem liga válida e sem as cotações daquela economia até uma nova escolha. Mapas fechados conservam
  a liga e os valores gravados. Falha na atualização ou lista vazia não retira a liga em uso.
- **Primeira coleta pendente:** o servidor indica quando uma liga listada aguarda o primeiro snapshot. Se a coleta for
  parcial, os itens das categorias pendentes ficam sem cotação e a interface avisa. Falhas de serviço mantêm o aviso
  de atualização indisponível.

Trocar de liga, ou escolher a primeira, apaga o que o leitor guardava das capturas anteriores: a próxima leitura do
inventário é refeita com os preços da liga nova.
A liga fica gravada em cada mapa e na sessão, e cada pilha de loot guarda o preço, a
fonte, a data da cotação e a taxa ex/div usados na leitura. Item sem cotação
aparece como "sem cotação" e fica fora da soma (não vale 0). Estatísticas, medianas e
comparações são sempre de uma liga só; os mapas de antes desse registro aparecem como
"liga não registrada". `TRUEDIV_PRICE_FEED_LEAGUE` só vale enquanto você não escolheu
uma liga na dashboard.

Cotação vencida: com mais de 7 dias, sem data legível ou mais de 1 dia à frente do relógio do PC, ela não vale. O item
fica sem cotação, e a taxa ex/div vence junto. O Divine Orb vale sempre 1 div. O mapa já gravado mantém o valor da hora
da leitura. O preço comunitário vale 14 dias, como o voto no servidor; a data dele é uma por liga (a do voto mais novo),
não uma por item, então um voto novo em qualquer item mantém os outros valendo: é um limite conhecido. O motor manda
quantas cotações valem, venceram ou faltam, e desde quando, em `state.prices.quotes`.

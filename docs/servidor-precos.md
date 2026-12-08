# Servidor de preços

## Feed de preços no Railway

O `Dockerfile` da raiz executa `python -m truediv.price_server`. Use uma
réplica, anexe um volume ao serviço e configure o health check em `/health`.
O diretório usa `RAILWAY_VOLUME_MOUNT_PATH` por padrão no Railway. Defina
`TRUEDIV_USER_AGENT` com o nome do aplicativo e um contato real. Em
`TRUEDIV_LEAGUE=auto`, cada coleta passa por todas as ligas que o poe.ninja
lista (até 8), cada uma com o seu snapshot. Nomes separados por vírgula fixam
as economias coletadas. `TRUEDIV_REFRESH_SECONDS` define o intervalo entre
coletas, com padrão de 3600 segundos. São cerca de 23 chamadas à fonte por
liga em cada coleta, mais uma por categoria extra configurada. Use
`TRUEDIV_PRICE_CATEGORIES=exchange:ConquerorRelics` para adicionar uma
categoria do câmbio. Use `stash:NomeDaCategoria` para a rota de itens do baú.
Separe as entradas por vírgula, com até 16 categorias adicionais. Os nomes
começam com uma letra ASCII e têm até 64 letras ASCII ou algarismos.

Após uma falha na coleta, a primeira tentativa ocorre em 300 segundos. O
intervalo dobra a cada falha consecutiva, até `TRUEDIV_REFRESH_SECONDS`.
Em caso de HTTP 429 do poe.ninja, o servidor espera também o prazo informado em
`Retry-After` (segundos ou data HTTP), limitado ao intervalo configurado.

Em modo automático, a cada 300 segundos entre coletas o servidor consulta só
a lista de ligas, com uma tentativa e sem seguir redirecionamentos. Uma liga nova entre as oito coletadas
antecipa a próxima coleta e reaproveita a lista recebida. O mesmo ocorre para
uma liga em `waiting_for_data` quando a lista informa explicitamente
`hasData: true`. Se a lista só identifica a liga que já está em espera,
a coleta segue o intervalo configurado.
O recuo por falha tem prioridade sobre a antecipação, e um HTTP 429 pausa
também as sondagens durante o prazo de espera.

Por réplica e por hora contínua, o teto conservador em modo automático é de
**11.280 tentativas ao poe.ninja** e **11.342 tentativas externas no total**.
São até 12 coletas, cada uma com 3 tentativas para a lista e até 3 por categoria
(8 ligas × 39 categorias), mais 12 sondagens. As demais fontes somam até 62
tentativas (RePoE, trade static e Currency Exchange). Com `N` ligas fixadas,
o teto é `1.404 × N + 62` tentativas externas por hora. Incluindo o limite
de redirecionamentos do urllib nas requisições que os seguem, o teto
conservador de requisições HTTP é de 464.542 em modo automático e
`41 × (1.404 × N + 62)` com ligas fixadas. Reinícios iniciam uma nova coleta.

Uma liga que sai de uma lista automática válida continua publicada com o
último snapshot por 24 horas a partir da primeira ausência confirmada.
`TRUEDIV_LEAGUE_GRACE_SECONDS` aceita um número inteiro positivo e tem padrão
de 86400. O campo aditivo `missing_since` em `/leagues.json` registra esse
horário em UTC e persiste no volume. Uma lista vazia, indisponível ou sem
nenhuma liga em comum com o índice anterior não remove ligas. Uma liga que
volta a aparecer perde a marca de ausência. Nomes fixados em
`TRUEDIV_LEAGUE` são publicados conforme a lista configurada.

`/health` responde 200 enquanto a thread de coleta estiver viva, inclusive
durante falhas temporárias da fonte, e 503 se a thread encerrar. Em
`/status.json`, `collector_alive` indica se a thread está viva.
`last_cycle_started` e `last_cycle_finished` são horários UTC, com valor
nulo até o primeiro início ou fim. `last_cycle_ok` indica o resultado do
último ciclo concluído e `consecutive_failures` volta a zero após um ciclo
sem falhas. A ausência confirmada de cotações pode resultar em
`waiting_for_data` com a coleta saudável.

O serviço publica `/catalog.json` com os metadados cumulativos, `/leagues.json`
com as ligas coletadas (data e quantidade de cotações de cada uma) e
`/prices.json?league=<id>` com o snapshot de uma liga. O app sempre pede a liga
pelo nome: quem escolhe é o jogador, na dashboard. O `/prices.json` sem liga
mantém o último snapshot completo até a primeira liga da lista ter um snapshot
completo. A resposta desse endpoint mantém o formato dos clientes antigos.
Os arquivos têm `ETag`.

As cotações incluem `listing_count` quando há contagem de anúncios. No snapshot
por liga, `volume_divine` mede o volume informado pelo poe.ninja em Orbes Divinos.
Quando a faixa vem da GGG, o campo usa o total negociado nas últimas horas
consultadas no Currency Exchange. O app avalia a baixa liquidez com os dados
disponíveis e grava esses dados com o lote. Volume medido de zero conta como
baixa liquidez. Volume ausente é ignorado nesse cálculo. Um servidor antigo
continua compatível e precisa ser atualizado para enviar o volume ao app.

O endpoint por liga aplica as faixas de preço antes de publicar as primeiras
moedas validadas. Se já houver moedas com cotações válidas, publica a próxima
atualização ao fim da coleta. Uma resposta com `status: "partial"` inclui
`pending_categories` com as categorias ainda pendentes. Categorias opcionais
podem retornar vazias ou só com metadados. Se todas as linhas com preço de uma
categoria falharem na validação do item, ela fica pendente. Um snapshot completo
tem `status: "ok"` e exige cotações válidas de moeda e de pelo menos um único.
Cotações de ciclos anteriores conservam suas datas em `categories`.
Quando todas as categorias respondem e ainda não há cotações válidas, o
endpoint retorna HTTP 200 com `league`, `status: "waiting_for_data"`,
`pending_categories` e `quotes: {}`. Uma falha que impede confirmar se há
cotações, sem snapshot salvo, retorna 503. Um nome fora da lista retorna 404.

O catálogo guarda os metadados e o endereço da arte dos novos IDs mesmo
quando não há preço. A coleta ignora linhas com preço nulo, ausente ou não
finito e usa as cotações válidas da mesma resposta. Uma categoria de câmbio
sem taxa mantém os metadados e fica sem novas cotações. Uma falha em uma
categoria não descarta os dados das demais. Cotações do baú usam a taxa
validada de Currency ou, se indisponível, a taxa validada de outra categoria
de câmbio da mesma liga.

**Acompanhamento do leitor.** Incorporar esses IDs ao índice do leitor usando
os metadados do catálogo, validar a identidade e as dimensões da arte,
reconstruir o índice determinístico fora de mapas e invalidar o cache de células
ao ativar a nova versão.

### Preço comunitário

O mesmo serviço recebe votos em `POST /community/v1/votes` e publica a
agregação por liga em `GET /community/v1/prices.json?league=<id>`. A cotação
oficial do snapshot (poe.ninja/poe2scout) é a âncora. O id de instalação é um
UUID que o próprio cliente inventa, então não serve de identidade: o que conta
é a origem de rede do voto (o IP do cliente atrás do proxy; no IPv6, o /64).
Regras (correção da F7 da auditoria de 28/11/2026):

- **Uma voz por rede e item:** vários votos da mesma origem viram uma voz só (o
  mais recente). `votes` e `networks` no `prices.json` contam redes distintas.
- **Com cotação oficial:** votos fora de 1/1,5× a 1,5× da cotação são
  descartados antes de contar (`clamped: true` quando houve descarte). Precisa
  de 5 redes distintas nos últimos 14 dias; o valor é a mediana aparada (corta
  20% de cada ponta, e sempre ao menos uma voz de cada lado).
- **Sem cotação oficial** (`only_source`): precisa de 8 redes, votos acima de
  100 div são descartados e, se o p75 passar de 4× o p25, não há consenso e o
  item não sai.
- A unidade de preço é **div** e o Divine Orb não recebe voto (`exchange:divine` volta 400).
- **Limites:** por hora, em memória, 30 votos por instalação e 120 por rede;
  por dia, no SQLite (valem depois de um restart), 150 votos por instalação,
  300 por rede e no máximo 5 instalações distintas por rede.
- **No app:** o valor comunitário usado nunca sai da faixa de 1,5× em volta da
  cotação oficial que o próprio app tem, mesmo que o servidor mande outra coisa,
  e item sem cotação oficial só usa o comunitário quando a linha traz `networks`
  com o quórum. O valor comunitário aparece com o ícone e a legenda
  "comunitário".

Os votos ficam em `community.sqlite3` no volume. O servidor guarda só HMACs com
o sal: o do id de instalação e o da origem de rede (nunca o IP em claro). O HMAC
da origem não troca por dia, para a mesma rede não ganhar uma voz nova a cada
dia, e é apagado junto com o voto depois de 14 dias. Ao subir esta versão, o
banco ganha a coluna `network` sozinho na inicialização; os votos antigos, sem
origem, não contam e expiram em 14 dias.

- `TRUEDIV_COMMUNITY_SALT`: segredo com pelo menos 32 caracteres (ex.:
  `python -c "import secrets; print(secrets.token_urlsafe(48))"`). Sem ele, as
  rotas `/community/` respondem 503 e o feed segue normal. Trocar o sal faz os
  votos antigos deixarem de substituir os novos da mesma instalação e separa as
  origens antigas das novas.
- `TRUEDIV_PROXY_HOPS`: quantos proxies confiáveis ficam na frente do serviço
  (padrão `0`, usa o endereço da conexão). **No Railway é obrigatório `1`**: com
  `0`, o endereço da conexão é o proxy do Railway, todos os jogadores viram uma
  rede só e o preço comunitário nunca fecha quórum (o serviço registra um erro
  na inicialização). Com `1`, o servidor usa a entrada mais à direita do
  `X-Forwarded-For`, que é a que o Railway escreve, quer ele substitua o
  cabeçalho, quer acrescente ao do cliente. Um valor maior que o número real de
  proxies deixa o cliente forjar a origem; uma CDN na frente do Railway pode
  somar uma entrada. Para conferir sem expor IPs, procure no log a linha
  `X-Forwarded-For da primeira requisição: N entrada(s)`: o esperado é ao menos
  `N >= TRUEDIV_PROXY_HOPS`.
- `TRUEDIV_PROXY_HOPS=1` só é seguro se o serviço for alcançável apenas pelo
  proxy do Railway (domínio público do Railway). Uma porta aberta direto (TCP
  proxy, outro domínio sem o proxy) ou outro serviço na rede privada do
  Railway pode mandar um `X-Forwarded-For` forjado e escolher a própria origem.
- CGNAT: jogadores atrás do mesmo IP público (operadora móvel, provedor com
  CGNAT) contam como uma voz só por item e dividem os limites por rede, inclusive
  o de 5 instalações por dia.

Os limites por hora ficam em memória: valem para uma réplica só e zeram quando
o serviço reinicia. Os limites por dia ficam no banco.

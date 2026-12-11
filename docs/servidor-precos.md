# Servidor de preços

## Feed de preços no Railway

O `Dockerfile` da raiz executa `python -m truediv.price_server` com o usuário
`truediv` (UID 10001). Use uma réplica e anexe um volume ao serviço. O
`railway.json` configura o health check em `/health`. Defina `RAILWAY_RUN_UID=0`
nas variáveis do serviço com volume antes do deploy. O Railway monta o
volume como root, e o script de inicialização ajusta o dono do diretório do
feed e troca para o usuário `truediv` antes de iniciar o servidor. O diretório
usa `RAILWAY_VOLUME_MOUNT_PATH` por padrão no Railway. Se a execução começar
sem privilégios e o diretório não aceitar escrita, o script sai com código 1
e indica `RAILWAY_RUN_UID=0`. Defina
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

O índice pode incluir `latest_app` com a versão estável do código implantado (`MAJOR.MINOR.PATCH`). O campo é opcional, mantém `schema_version` em 1 e é ignorado por clientes antigos.

Após uma falha do ciclo, a primeira tentativa ocorre em 300 segundos. O
intervalo dobra a cada falha consecutiva, até `TRUEDIV_REFRESH_SECONDS`.
Em caso de HTTP 429 do poe.ninja, o servidor espera também o prazo informado em
`Retry-After` (segundos ou data HTTP), limitado ao intervalo configurado.

Em modo automático, a cada 300 segundos entre coletas o servidor consulta só
a lista de ligas, com uma tentativa e sem seguir redirecionamentos. Um ID novo
entre as oito primeiras ligas antecipa a próxima coleta, que reaproveita a
lista recebida. O campo aditivo `listed_ids` em `/leagues.json` é de uso interno
e guarda até os 50 primeiros IDs da última lista usada para coleta, inclusive
IDs abaixo do limite de coleta. A reordenação dos IDs conhecidos e o estado
`waiting_for_data` seguem o intervalo normal. Durante o recuo, uma sondagem
pode consultar a lista, mas a próxima coleta espera pelo prazo agendado. Um
HTTP 429 da fonte pausa também as sondagens durante o prazo de espera.

Com o intervalo padrão, uma lista estável e sem categorias extras, três ligas
geram cerca de **81 requisições por hora ao poe.ninja**. São 69 consultas de
mercado e 12 de lista, incluindo as sondagens. Com o cache das fontes auxiliares
preenchido, o Currency Exchange acrescenta em geral uma consulta por hora, e
os catálogos auxiliares são atualizados diariamente.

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
`TRUEDIV_LEAGUE_GRACE_SECONDS` aceita um inteiro maior ou igual a
`TRUEDIV_REFRESH_SECONDS`. Vazio ou só espaços usa 86400. O campo aditivo
`missing_since` em `/leagues.json` registra esse
horário em UTC e persiste no volume. Uma lista vazia, indisponível ou sem
nenhuma liga em comum com o índice anterior preserva as ligas antigas. Uma
liga que volta a aparecer perde a marca de ausência. Ligas que seguem na
fonte e ficam abaixo das oito primeiras saem do índice na próxima coleta.
Ao fixar `TRUEDIV_LEAGUE`, inclua todos os IDs publicados em `/leagues.json`,
inclusive os em carência, para mantê-los disponíveis. O servidor retira
imediatamente da lista os IDs omitidos na configuração.

`/health` responde 200 enquanto a thread de coleta estiver viva, inclusive
durante falhas temporárias da fonte, e 503 se a thread estiver inativa. Se a
thread encerrar inesperadamente, o processo registra a falha e sai com
código 1 para acionar a política de reinício. Em
`/status.json`, `collector_alive` indica se a thread está viva.
`last_cycle_started` e `last_cycle_finished` são horários UTC, com valor
nulo até o primeiro início ou fim. `last_cycle_ok` indica o resultado do
último ciclo concluído e `consecutive_failures` conta as falhas consecutivas
do ciclo. O ciclo falha se o poe.ninja retornar HTTP 429 ou se a lista de
ligas não puder ser obtida ou validada, como em caso de HTTP 4xx ou 5xx, erro de
transporte ou lista vazia. Na coleta de mercados, o ciclo para com falha após
duas ligas consecutivas em que todos os mercados deram erro de transporte ou
HTTP 5xx. Se houver uma única liga a coletar, basta a falha de todos os seus
mercados. Exceções que interrompem o ciclo também acionam o recuo.

`league_errors` registra as falhas locais do último ciclo, com o ID da liga
como chave. Cada entrada pode ter `error` para a falha da liga e
`categories` com códigos por categoria, como `{"UniqueWeapons": "HTTP 503"}`.
O mapa vazio indica que o ciclo não registrou erros por liga. Falhas de
mercado isoladas, incluindo uma única liga indisponível entre ligas saudáveis,
mantêm o agendamento normal e as sondagens ativas. Se uma exceção inesperada
interromper uma liga, o coletor registra o erro, passa pelas demais ligas e
agenda a nova tentativa com recuo. Uma liga em `waiting_for_data` pode
aparecer em um ciclo saudável e sem erros locais.

`max_response_bytes` mostra quantos bytes foram lidos da maior resposta do
poe.ninja no último ciclo concluído. O valor é nulo quando nenhum corpo foi
lido e chega a 4.194.305 bytes se uma resposta ultrapassar o teto de 4 MiB.
Quando há uma medição, o log de nível INFO registra o tamanho e a categoria
da maior resposta.

O serviço publica `/catalog.json` com os metadados cumulativos, `/leagues.json`
com as ligas coletadas (data e quantidade de cotações de cada uma) e
`/prices.json?league=<id>` com o snapshot de uma liga. O app sempre pede a liga
pelo nome: quem escolhe é o jogador, na dashboard. O `/prices.json` sem liga
mantém o último snapshot completo até a primeira liga da lista ter um snapshot
completo. A resposta desse endpoint mantém o formato dos clientes antigos.
Os arquivos têm `ETag`.

Um índice com JSON inválido ou estrutura inválida é tratado como vazio e
reescrito na próxima publicação. Se o volume impedir a leitura de um índice
existente, o ciclo falha, o índice e os horários `missing_since` são
preservados e as solicitações que dependem do índice recebem HTTP 503 enquanto
a leitura estiver indisponível.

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

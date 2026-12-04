# Como o TrueDiv foi feito

[English](how-it-was-built.md) | Português | [日本語](how-it-was-built.ja.md)

O TrueDiv foi *vibe coded*. As IAs escreveram o código. Eu jogo Path of Exile 2
e defini o produto, as regras de captura e o que podia entrar no lançamento.
Usei uma IA como tech lead e outras como executoras.

O primeiro commit é de 23/11/2026. A v1.0.0 saiu em 03/12/2026.
Foram cerca de 925 commits no repositório privado de desenvolvimento.
O repositório público começa com um histórico novo.
A suíte tem 5.344 testes Python e 1.202 testes do overlay, executados em Node.

## Decisões que eu tomei

- **Captura passiva.** Proibi leitura e injeção de memória do jogo e movimento
  do mouse para manter a captura passiva por padrão. A única tecla permitida
  é a do inventário, depois de o jogador confirmar a tecla e quando o app detecta
  a saída do mapa. O app confere o foco do jogo antes de cada envio.
  Se o inventário já estiver aberto, o app lê a grade diretamente.
  Ele fecha apenas o inventário que abriu. [Regras de contribuição](../AGENTS.md)
- **Reconhecimento de itens.** Escolhi comparar a arte do catálogo por
  correlação de imagem. Proibi treinar modelos para reconhecer itens e
  aprovei cada exceção separadamente.
  - **23/11.** Aprovei um kNN leve com exemplos locais para comparar
    a forma dos dígitos da pilha.
  - **24–25/11.** Aprovei MobileNetV2 em ONNX, só na CPU, com cabeças
    treinadas em variações sintéticas dos ícones do catálogo. O modelo reduz
    a lista de candidatos a item único. A confirmação exige correlação
    com o ícone. [Regras de contribuição](../AGENTS.md) · [Arquitetura](arquitetura.md)
- **25/11. Prova cega de uso único.** Decidi congelar cada conjunto antes de medir. Depois da medição, ele passa a servir ao desenvolvimento. Exigi dados novos para que a prova seguinte continue cega.
- **26/11. Envio voluntário de recortes.** Aprovei a coleta para melhorar o leitor, com consentimento explícito e desligada por padrão. O envio contém só a célula rotulada em pixels crus RGB de 64×64, com identificador anônimo gerado com HMAC. Exigi esquema estrito e importação em quarentena.
- **27/11. Sugestão da tecla do inventário.** Autorizei ler a configuração do jogo no disco, em modo somente leitura, para descobrir a tecla já configurada. O app sugere a tecla uma vez. Confirmar ou dispensar encerra a sugestão nas aberturas seguintes.
- **Meta interna de 99%.** Exigi evidência, aprovação no gate e meu OK para mudar o leitor. O gate falha fechado para que uma medição incompleta impeça a aprovação.
- **Cotação ausente.** Mantive o item fora da soma para que a falta de preço não vire zero. Preservei as marcas de incerteza (`~` e `?`).
- **Dados de jogadores.** Mantive os dados fora do Git e usei dados sintéticos com os agentes para testar sem expor capturas de jogadores.
- **Licenças antes da abertura.** Eu tinha pedido um efeito visual igual
  ao de outro tracker. A auditoria encontrou uma cópia literal sem licença.
  O efeito foi reescrito em sala limpa a partir do requisito. Incluí os avisos
  de terceiros e o código-fonte do FFmpeg (LGPL) no instalador e na release.
- **Escopo do lançamento.** Limitei a entrega à landing page e ao
  repositório. Deixei o vídeo para depois.

### 03/12 — Estudo de concorrentes

Só soube que existiam ferramentas parecidas na reta final do desenvolvimento. O TrueDiv foi desenhado sem conhecê-las. Quando descobri, estudei o que elas fazem para ver se alguma técnica melhorava o meu leitor.

- Transformei as técnicas em protótipos atrás de flags e medi em A/B nos meus conjuntos de desenvolvimento.
- Só aprovei a mudança sem custo medido. A quantidade fica pendente quando faltam moldes de dígito.
- Deixei a deduplicação de recortes de fora. Os repetidos eram 0,08% e o tempo não mudou.
- Deixei de fora a margem sobre o item rival. Ela abriu pendências sem ganho medido.
- Implementei os protótipos sem copiar código dessas ferramentas.

Comparei as abordagens do MrW Overlay e do Juice Journal (ambos de código aberto, MIT) e do Juice Tools (web, código fechado), sem executar as ferramentas ou medir o acerto delas. Vi técnicas em comum, como cache por hash dos pixels. O MrW Overlay e o TrueDiv usam correlação normalizada.

| Ponto | O que vi no estudo | O que implementei no TrueDiv |
| --- | --- | --- |
| Imagem | O jogador envia um print ao serviço web do Juice Tools no fim da sessão. | O app lê o inventário ao sair do mapa (a tecla automática só depois de o jogador confirmar). A leitura roda no PC, offline. A rede serve a cotações e catálogo e, só se o jogador quiser, a sugestão de preço e o envio de recortes. |
| Itens em várias células | O MrW Overlay rejeita as partes. O Juice Journal não reconstrói o item. | Um classificador de divisórias e um solver global reconstroem o item. |
| Itens únicos | Ficam fora do tracker no MrW Overlay e no Juice Journal. | Pré-seleção leve e confirmação por correlação com o ícone. |
| Lucro | Não avaliei. | Lucro líquido por mapa (loot menos custo de entrada), p25/p50/p75 e Div/h no mapa e na sessão. |
| Incerteza | Não avaliei. | Item sem cotação fica fora da soma e marcado. Quantidade incerta fica pendente para conferir. |
| Prova de acerto | Não avaliei. | Gate que falha fechado, provas cegas de uso único e meta interna de 99%. |

#### Decisões técnicas no leitor

- **Itens de várias células.** Uso regressão logística nas 103 divisas entre vizinhas, com cerca de
  30 pistas baratas de pixel (cor, gradiente, linha central e continuidade da arte). Um solver global
  escolhe retângulos de tamanhos válidos que melhor explicam as divisas da grade inteira, preservando itens grandes que decisões por célula podem quebrar.
- **Únicos.** Calibro a escala do ícone de catálogo por tamanho para reproduzir como o jogo o desenha.
  Comparo por correlação normalizada (NCC) em meia resolução, com deslocamento de ±1 px, mascarando
  soquetes e o líquido dos frascos 1×2. O modelo leve abre a lista de candidatos. A confirmação
  exige NCC e pode cair por uma segunda evidência. Em 1×1, uma arte monetária que empata ou supera
  o NCC veta o único. Isso reduz o risco de runas, tábuas ou fragmentos parecidos com anéis e amuletos inflem o lucro.
- **Cascata monetária.** Uso o leitor ampliado nas peças 1×1 que o leitor de moedas deixou sem reconhecer,
  inclusive nas candidatas a único para o veto. Exijo NCC mínimo e margem sobre a melhor arte de equipamento
  ou único para descartar sósias. Uma medição anterior no gabarito nativo de desenvolvimento registrou 69/69 monetários, zero falsos positivos e 12–16 ms por célula.
- **Silhuetas parecidas.** Comparo cor e contornos no miolo para distinguir ícones de formas quase iguais.
- **Dígitos da pilha.** Uso moldes e kNN sobre a forma, com exemplos reais rotulados. Distingo número lido,
  ausência de dígito e leitura incerta. Sem dígito, a quantidade é 1. Para itens empilháveis, incerteza
  ou moldes incompletos deixam a quantidade pendente. Deixo os ambíguos fora do lucro para conferência.
- **Cache exato.** Uso BLAKE2b de 128 bits sobre os pixels dos quais o resultado depende, em um LRU
  limitado e seguro para threads. A maior parte da grade fica igual entre o Refúgio e a volta do mapa,
  então reaproveito resultados idênticos aos do recálculo.
- **Tooltip.** Reaproveito peças ocultas da última leitura completa se nenhuma mudança real foi detectada
  nessas células e nenhuma peça cruza a borda da área coberta. Sem essa evidência, o overlay pede para tirar o mouse de cima dos itens.
- **Leitura passiva.** Comparo miniaturas da grade de 12×5 células, com 4×4 pixels por célula, para detectar mudanças de itens ou pilhas antes da leitura completa.

## Como orquestrei as IAs

Usei Claude Code como tech lead, Codex e subagentes do Claude como
executores e Gemini/Antigravity em tarefas pontuais. O tech lead dividia
o trabalho, escrevia contratos, delegava, revisava e integrava. Só escrevia
código quando eu pedia.

Escolhi modelo e esforço pelo risco. Reservava o modelo mais barato para
buscas, o intermediário para tarefas mecânicas e o mais forte para bugs
e revisões. O revisor usava um modelo pelo menos tão forte quanto o do
executor. Dei um responsável a cada arquivo e uma worktree Git a cada
parte.

O revisor era independente. Recebia só o código e formava o próprio parecer.
Limitei a revisão a duas rodadas por parte. Um achado novo abria outra
parte, com outro revisor. Em frentes longas, formei times e deixei um
revisor responsável pelo ciclo. Ele devolvia a mudança ao executor até
o critério de fechamento ser atendido.

Antes da junção, eu exigia a suíte local completa sobre o hash exato que
entraria na `main`. Uma trava de arquivo permitia um único processo pesado
por vez. Assim, medições e suítes tinham a CPU disponível para rodar.
Depois do deploy, eu conferia o servidor de cotações.

Eu acompanhava cada parte por um arquivo de progresso lido por um painel.
O arquivo registrava estado, bloqueio, decisão e validação. Os relatórios
eram curtos, em formato fixo, com **decisões numeradas que eu podia responder
com sim ou não**. As rodadas autônomas noturnas tinham limites para impedir
processos concorrentes e encerrar ciclos sem resultado. No **modo jogo**,
os agentes trabalhavam sem abrir janelas nem roubar o foco enquanto eu jogava.

Reservei para mim a aprovação de mudanças no instalador, nas licenças e no
repositório. Mensagens dos agentes serviam apenas como registro de andamento.
Se uma permissão era negada, os agentes respeitavam a decisão.

## Como organizei os prompts

Organizei as instruções em camadas. As regras globais de desenvolvimento
valiam para todas as IAs. No projeto, todos liam o mesmo `AGENTS.md`.
O `CLAUDE.md` importava esse arquivo e acrescentava o papel de tech lead.
O contrato da tarefa completava as instruções.

Eu escrevia cada contrato no mesmo formato.

1. Objetivo.
2. Onde ler, com referências aos arquivos para consulta direta.
3. Critério de aceite no formato dado, quando, então.
4. O que era proibido.
5. Comandos de validação.
6. Entrega em N linhas.

O critério vinha antes do código. Eu exigia um teste derivado dele que
falhasse pela asserção antes de passar com a mudança.

Escrevi as regras globais como **“Não fazer”**. Cada regra veio de um erro
real em produção ou em auditoria. Estes eram alguns dos requisitos.

- Manter resultados de falha técnica pendentes de confirmação do parceiro.
- Impedir que `NaN` e `Infinity` saiam em JSON.
- Manter a verificação de TLS ativa.
- Gravar arquivos por substituição atômica.
- Usar fuso explícito.
- Injetar o relógio nos testes de validade.

Usei skills portáteis, com um único `SKILL.md` por skill e casos de teste.
O mesmo arquivo funcionava no Claude Code, no Codex e no Antigravity.
O tech lead repassava a skill aplicável na íntegra ao executor.
Entre elas estavam coordenação de IAs, medição de acurácia com prova cega,
rótulo duplo e limite inferior de Wilson, QA de “usuário burro”, revisão de
PR, revisão de design e relatório.

Eu começava a revisão pelo `git diff --stat` e pedia só os trechos relevantes
dos logs. Quando o contexto crescia demais, passava o arquivo de estado
a um agente novo. Exigia conferência de URLs, dados e afirmações.
O que ainda precisava de conferência saía como **“não verificado”**.

## O que deu errado e o que aprendi

- Uma prova cega ficou abaixo da meta. Registrei o resultado como medido.
- Executores em sandbox não conseguiam fazer commit nem pegar a trava
  de medição. Passei esses passos ao tech lead.
- A cópia do efeito visual só apareceu na auditoria de licenças.
  Transformei a lição em regra.
- O CI do GitHub ficou desligado por um período. Usei a suíte local
  sobre o hash exato como verificação antes da junção.

## Como uma mudança era verificada

Usei testes de contrato entre o overlay e o motor. Os testes de regressão
cobriam casos como a reentrada no mesmo mapa e os totais do período.
O hook de pré-commit roda ESLint e Prettier no overlay e Ruff em Python
nos arquivos preparados para commit.
[Contrato de comandos](../tools/command_fields_test.mjs) · [Totais do período](../tests/test_period_totals.py) · [Hook](../overlay/.husky/pre-commit)

Na preparação para publicar, comparei as árvores sintáticas dos módulos
Python do motor (`truediv/`) com as da `main`, desconsiderando docstrings.
A comparação verificou que a revisão de texto preservou o código executado.

## Como medi o leitor

Apliquei a meta às células com itens do catálogo. Células vazias ficam fora.
Medi o acerto do item e o da quantidade separadamente. Medidas ausentes,
resultados incompletos e casos pendentes de conferência bloqueiam o gate.
[Meta e limites do leitor](../README.pt-BR.md#limites-conhecidos)

O TrueDiv continua experimental e ainda erra itens. A meta segue interna.
Deixei a validação do tempo de leitura e o leitor de baú para depois.
[Limites conhecidos](../README.pt-BR.md#limites-conhecidos)

## Dados e números

Mantive a geração do pacote de suporte no próprio computador. Ele mascara
caminhos e segredos nos logs.
[Privacidade e rede](../README.pt-BR.md#privacidade-e-rede) · [Pacote de suporte](../truediv/support_bundle.py) · [Grades sintéticas](../tests/synthetic_grids.py)

Usei `~` para estimativas e `?` para leituras incompletas. O motor calcula
o valor do loot menos o custo de entrada. O overlay exibe o resultado recebido.
As gravações de uma leitura ficam na mesma transação. Arquivos como o
pacote de suporte usam substituição atômica.
[Lucro e marcas](../README.pt-BR.md#o-que-significam-firme--e-) · [Modelo do mapa](../truediv/run_model.py) · [Gravação de leituras](../truediv/engine_late.py)

## Como abri o código

Usei um manifesto de inclusão para preparar a árvore pública. A exportação
passou por varreduras de segredos, dados pessoais e nomes. Pedi uma auditoria
independente da cópia exportada e apliquei as correções na fonte.

# Como o TrueDiv foi feito

[English](how-it-was-built.md)

O TrueDiv foi *vibe coded*. Agentes de IA escreveram o código. O dono, que joga Path of Exile 2, definiu o produto, as regras e o que podia entrar. Uma IA atuou como tech lead, dividiu o trabalho, coordenou executores diferentes e reuniu as entregas.

## Como o trabalho foi organizado

Cada tarefa tinha uma worktree Git e um critério de aceite. Um arquivo de progresso registrava o estado de cada parte, e as decisões do dono eram registradas com data. O parecer final cabia a um revisor independente de quem escreveu a mudança. A regra de coordenação limitava cada parte a duas rodadas de revisão. Um achado novo virava outra parte, com outro revisor.

O procedimento de integração exigia rodar a suíte local completa sobre o hash exato a integrar na `main`. Nos períodos em que o CI do GitHub estava desligado para mudanças no app, a checagem era feita localmente antes da junção.

## Regras do jogo

A leitura é passiva por padrão. O projeto proíbe ler ou injetar memória do jogo e mover o mouse. A única tecla que o app pode enviar é a do inventário, após confirmação do jogador, ao detectar a saída do mapa e com o jogo em foco. Se o inventário já estiver aberto, o app lê a grade sem enviar tecla. Ele fecha apenas o inventário que abriu. [Regras de contribuição](../AGENTS.md)

O leitor usa a arte do catálogo e comparação determinística de imagens. As exceções evitam modelos pesados e rodam na CPU. Os dígitos da pilha usam kNN com exemplos locais para comparar a forma dos algarismos. Para itens únicos, MobileNetV2 e classificadores leves treinados com variações sintéticas dos ícones reduzem a lista de candidatos. A decisão final continua sendo pela correlação com o ícone. [Regras de contribuição](../AGENTS.md) · [Arquitetura](arquitetura.md)

## Como uma mudança era verificada

O teste nasce do critério de aceite e deve falhar pela asserção antes de passar com a correção. Testes de contrato cobrem a comunicação entre o overlay e o motor. Testes de regressão preservam casos como a reentrada no mesmo mapa e a contagem dos totais do período. O hook de pré-commit roda ESLint e Prettier no overlay e Ruff em Python, nos arquivos preparados para o commit. [Contrato de comandos](../tools/command_fields_test.mjs) · [Totais do período](../tests/test_period_totals.py) · [Hook](../overlay/.husky/pre-commit)

Na preparação para publicação, os módulos Python do motor (`truediv/`) tiveram suas árvores sintáticas comparadas com as da `main`, desconsiderando docstrings. A comparação verificou que a revisão do texto preservou o código executado.

## Como o leitor foi medido

A meta interna é **99% de acerto nas células com itens do catálogo**. Células vazias ficam fora, e o acerto do item e o da quantidade são medidos separadamente. O gate falha fechado. Medidas ausentes, resultados incompletos e pendências de conferência impedem declarar a meta atingida. [Meta e limites do leitor](../README.pt-BR.md#limites-conhecidos)

Cada prova cega é congelada antes da avaliação e medida uma única vez. Depois disso, o conjunto passa a servir ao desenvolvimento e a próxima prova exige dados novos. A regra para mudar o leitor exige evidência, validação no gate e aval do dono. O TrueDiv ainda é experimental, erra itens e não publica uma taxa de acerto garantida. A validação do tempo de leitura e o leitor de baú ficaram para depois. [Limites conhecidos](../README.pt-BR.md#limites-conhecidos)

## Dados e números

Capturas e dados de jogadores ficam fora do Git. Os agentes usam dados sintéticos para testar o app. O pacote de suporte é criado localmente e mascara caminhos e segredos nos logs. O envio de um recorte rotulado exige consentimento e vem desligado por padrão. [Privacidade e rede](../README.pt-BR.md#privacidade-e-rede) · [Pacote de suporte](../truediv/support_bundle.py) · [Grades sintéticas](../tests/synthetic_grids.py)

Um item sem cotação fica fora da soma e mantém a indicação de incerteza. Na interface, `~` indica estimativa e `?` indica leitura incompleta. O motor aplica a regra do lucro, valor do loot menos custo de entrada, e o overlay exibe os valores recebidos. As gravações relacionadas de uma leitura são reunidas em uma transação, e arquivos como o pacote de suporte são gravados por substituição atômica. [Lucro e marcas](../README.pt-BR.md#o-que-significam-firme--e-) · [Modelo do mapa](../truediv/run_model.py) · [Gravação de leituras](../truediv/engine_late.py)

## Como o código foi aberto

A árvore pública foi preparada com um manifesto de inclusão. A exportação passou por varreduras de segredos, dados pessoais e nomes, além de uma auditoria independente da cópia resultante. As correções da auditoria foram feitas na fonte. O repositório público começa com uma árvore revisada em um histórico novo.

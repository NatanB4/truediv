# Arquitetura

O motor Python monitora o Client.txt, acompanha a instância do mapa e lê a grade visível de inventário. A diferença entre a grade inicial e a volta ao esconderijo alimenta o cálculo do lucro. O SQLite mantém as sessões, os custos e as leituras no computador do jogador.

O processo principal do Electron inicia o motor e troca mensagens por stdin e stdout. O preload expõe ações do aplicativo à interface Vue. O servidor Python de preços coleta os dados públicos da liga. O leitor usa o catálogo local e funciona com o feed desligado.

Consulte os READMEs para o fluxo de consentimento, os destinos de rede e a retenção. As regras de captura e reconhecimento estão em AGENTS.md.

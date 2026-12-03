# Mascote: guia da primeira sessão

Um passeio de 6 passos pela dashboard, na voz do Breu, para quem abre o
TrueDiv pela primeira vez. Cada passo tem no máximo dois balões de até 60
caracteres, com as falas definidas em `overlay/src/mascot-texts.js`.

## Como funciona

- **Quando aparece:** na primeira abertura da dashboard, uma vez. Nunca com o
  jogador dentro de um mapa; se ele entrar num mapa no meio, o guia pausa e
  volta no Hideout.
- **Controle é do jogador:** avança no botão "Próximo" (ou Enter); "Pular"
  encerra em qualquer passo (ou Esc). Nada avança sozinho.
- **Destaque:** o elemento apontado ganha um contorno dourado e o Breu fica ao
  lado dele; o resto da tela continua visível e clicável.
- **Rever depois:** um item "Rever o guia do Breu" nas configurações.
- **Mascote escondido:** o guia não aparece.
- **`prefers-reduced-motion`:** só as poses paradas, sem gestos.
- **Som:** só um miado neutro (`meow-1` a `meow-3`) no passo 1.

## Passos

| # | Assunto | Balões | Pose e gesto | Elemento apontado |
| --- | --- | --- | --- | --- |
| 1 | Apresentação | "Oi, eu sou o Breu. Fico de olho no seu loot." / "São cinco paradas rápidas. Pode pular quando quiser." | `tip` com `tip-wave` | nenhum; o Breu fica no centro, abaixo do cabeçalho |
| 2 | Base do loot | "No Hideout eu leio seu inventário. Essa é a base." / "Loot é só o que entrar depois dela, durante o mapa." | `tip` | o painel de loot do mapa atual |
| 3 | Estratégia × sessão | "Sessão é um período de jogo que começa do zero." / "Estratégia é quanto custa entrar no mapa." | `tilt` e depois `tip` | primeiro o seletor de sessão no cabeçalho; no segundo balão, o botão "Estratégias" |
| 4 | Overlay | "O overlay fica sobre o jogo, pequeno e quieto." / "Use este botão para mostrar ou ocultar o overlay." | `happy` | o botão do overlay no cabeçalho da dashboard |
| 5 | Confiança do lucro | "Lucro é loot menos custo. Eu digo o quanto confio." / "Selo verde: custo conferido. Âmbar ou *: desconfie." | `alert` (sem `alert-hop`: é explicação, não aviso) | o selo de custo de um mapa no registro de mapas ("Custo confirmado", "Custo parcial", "Custo não visto") e o asterisco âmbar ao lado do loot |
| 6 | Esconder o Breu | "Falo pouco. Se ainda assim cansar, pode me esconder." / "É em Configurações, na seção Mascote (Breu)." | `ok` (piscadinha, pata no peito) | a engrenagem de Configurações |

Ao terminar o passo 6 (ou ao pular), o Breu volta para o `idle` e a agenda de
gestos ociosos começa a contar.

## Notas para quem implementa

- **Sem registro de mapas ainda** (primeira abertura, nenhum mapa feito): o
  passo 5 aponta o cabeçalho da coluna de custo do registro vazio, e o passo 2
  aponta o painel de loot vazio. O texto não muda.
- **Passo 4:** o guia aponta o botão do overlay no cabeçalho. Mostrar ou ocultar
  o overlay preserva o passo atual.
- **Passo 6:** a chave fica em Configurações, na seção "Mascote (Breu)" (dashboard) e no
  bloco com o mesmo nome do painel do overlay.
- Os textos entram no mesmo arquivo das falas (`overlay/src/mascot-texts.js`),
  não espalhados pelo componente.

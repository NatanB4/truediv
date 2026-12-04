# Mascote: guia da primeira sessão

Um passeio de 6 passos pela dashboard para quem abre o TrueDiv pela primeira
vez. Cada passo tem no máximo dois balões de até 60 caracteres. As falas do
Breu ficam em `overlay/src/mascot-texts.js` e as versões em texto em
`overlay/src/mascot-guide.js`.

## Como funciona

- **Quando aparece:** quando a dashboard abre e a sessão está confirmada. O
  guia pausa dentro de mapas e volta no Hideout. Se a dashboard ficar fechada
  durante toda a primeira sessão, o guia pendente abre em texto depois.
- **Controle é do jogador:** avança no botão "Próximo" (ou Enter); "Pular"
  encerra em qualquer passo (ou Esc). Nada avança sozinho.
- **Destaque:** o elemento apontado ganha um contorno dourado e o Breu fica ao
  lado dele; o resto da tela continua visível e clicável.
- **Rever depois:** escolha "Sempre" e use "Rever o guia do Breu" em
  Configurações › Mascote (Breu).
- **Mascote escondido:** o guia continua em texto, sem o Breu e sem miado.
- **`prefers-reduced-motion`:** só as poses paradas, sem gestos.
- **Som:** só um miado neutro (`meow-1` a `meow-3`) no passo 1.

## Passos

| # | Assunto | Balões | Pose e gesto | Elemento apontado |
| --- | --- | --- | --- | --- |
| 1 | Apresentação | "Oi, eu sou o Breu. Fico de olho no seu loot." / "São cinco paradas rápidas. Pode pular quando quiser." | `tip` com `tip-wave` | nenhum; o Breu fica no centro, abaixo do cabeçalho |
| 2 | Base do loot | "No Hideout eu leio seu inventário. Essa é a base." / "Loot é só o que entrar depois dela, durante o mapa." | `tip` | o painel de loot do mapa atual |
| 3 | Estratégia × sessão | "Sessão é um período de jogo que começa do zero." / "Estratégia é quanto custa entrar no mapa." | `tilt` e depois `tip` | primeiro o seletor de sessão no cabeçalho; no segundo balão, o botão "Estratégias" |
| 4 | Overlay | "O overlay fica sobre o jogo, pequeno e quieto." / "Use este botão para mostrar ou ocultar o overlay." | `happy` | o botão do overlay no cabeçalho da dashboard |
| 5 | Selo de custo | "Lucro é loot menos custo. O selo vê os itens da estratégia." / "Âmbar: só parte deles sumiu do inventário. Confira o custo." | `alert` (sem `alert-hop`: é explicação, não aviso) | o selo de custo de um mapa no registro de mapas ("Sumiu do inventário", "Não sumiu do inventário", "Sumiu em parte") |
| 6 | Escolha de exibição do Breu | "Depois do guia, só fico se você quiser." / "A escolha fica em Configurações › Mascote (Breu)." | `ok` (piscadinha, pata no peito) | a engrenagem de Configurações |

Ao terminar o passo 6 ou pular o guia, o Breu some para quem está em "Só no
guia" e continua para quem escolheu "Sempre".

## Notas para quem implementa

- **Sem registro de mapas ainda** (primeira abertura, nenhum mapa feito): o
  passo 5 aponta o cabeçalho da coluna de custo do registro vazio, e o passo 2
  aponta o painel de loot vazio. O texto não muda.
- **Passo 4:** o guia aponta o botão do overlay no cabeçalho. Mostrar ou ocultar
  o overlay preserva o passo atual.
- **Passo 6:** a escolha entre "Só no guia", "Sempre" e "Nunca" fica em
  Configurações, na seção "Mascote (Breu)" da dashboard e no bloco com o mesmo
  nome do painel do overlay.

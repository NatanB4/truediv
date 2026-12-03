// Motor novo (voltou de uma queda ou de um reinício planejado): o que a dashboard pediu ao anterior e ficou sem resposta
// é pedido de novo, senão trocar o período ou a sessão com o motor parado deixaria "Carregando…" para sempre.
// `settings`: com as Configurações abertas, pede também o que só elas pedem ao abrir (M2/M4 da revisão da interface).
export function askAgain({ api, history, sessions, requestDrops, settings = null }) {
  history.load({ keepSelection: true });
  sessions.refresh();
  sessions.requestStats();
  requestDrops();
  if (!settings) return;
  settings.reset();
  api.command('backups');
  api.command('data_usage');
}

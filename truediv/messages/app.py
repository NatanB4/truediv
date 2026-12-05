MESSAGES = {
    "engine.command.db_busy": "Banco travado por outro programa; nada foi alterado, tente de novo.",
    "engine.command.failed": "Não foi possível concluir isso agora. O detalhe ficou no truediv.log.",
    "engine.command.number_out_of_range": "Pedido com número fora da faixa; nada foi alterado.",
    "engine.command.period_invalid": "Período inválido.",
    "engine.data.capture_removed": "1 arquivo de captura da volta apagado.",
    "engine.data.captures_removed": "{files} arquivos de captura da volta apagados.",
    "engine.data.previews_unavailable": "Não foi possível acessar as prévias de leitura. Tente apagar as capturas novamente.",
    "engine.data.retention_invalid": "Escolha uma retenção da lista.",
    "engine.demo.simulated": "Modo demo: dados simulados.",
    "engine.error.db_busy": (
        "O banco do TrueDiv está travado por outro programa. O que foi lido fica guardado e é gravado quando ele "
        "liberar; feche o programa que abriu o banco."
    ),
    "engine.error.db_corrupt": (
        "O banco do TrueDiv tem uma parte ilegível. Feche e abra o TrueDiv: se ele não abrir, a tela oferece a "
        "última cópia. Nada foi apagado."
    ),
    "engine.error.db_unavailable": (
        "O TrueDiv não conseguiu usar o banco agora (permissão, disco ou sincronização da pasta). Pause o OneDrive,"
        " o Dropbox ou o antivírus nessa pasta; o detalhe ficou no truediv.log."
    ),
    "engine.error.disk_full": (
        "Disco cheio: o TrueDiv não consegue gravar o que leu. Libere espaço no disco para continuar."
    ),
    "engine.error.quit_unsaved": (
        "O TrueDiv fechou sem conseguir gravar {maps} mapa(s) no banco. O detalhe ficou no truediv.log."
    ),
    "engine.error.saved_late": "Banco de volta: o que ficou guardado foi gravado.",
    "engine.error.unexpected": (
        "Algo deu errado no motor do TrueDiv. Ele continua rodando; o detalhe ficou no truediv.log."
    ),
    "engine.seed.dev_failed": (
        "Não foi possível preparar todos os modelos e catálogos: alguns itens podem não ser reconhecidos."
    ),
    "engine.seed.dev_preparing": "Preparando {files} arquivos do catálogo e dos modelos (só na primeira abertura).",
    "engine.seed.disk_full": (
        "Disco cheio: os dados do TrueDiv não foram preparados por inteiro. Libere espaço no disco e abra de novo."
    ),
    "engine.seed.files_failed": (
        "{files} arquivos do TrueDiv não foram preparados: alguns itens podem não ser reconhecidos. Abra de novo."
    ),
    "engine.seed.first_time": (
        "Preparando os dados pela primeira vez ({files} arquivos). Pode levar um minuto; o TrueDiv abre sozinho em "
        "seguida."
    ),
    "engine.seed.updating": (
        "Atualizando os dados do TrueDiv ({files} arquivos). Pode levar um minuto; ele abre sozinho em seguida."
    ),
    "engine.startup.already_running": "Outro motor do TrueDiv já está rodando. Este fecha sem enviar teclas.",
    "engine.startup.failed": (
        "Não foi possível iniciar a captura. Confira o Client.txt, o cache e a sessão do Windows. O detalhe ficou "
        "no truediv.log."
    ),
    "engine.startup.reading": "Lendo {log_path}. Capturas em {captures_path}.",
    "engine.startup.restarting": "O motor parou por um erro inesperado e vai reiniciar.",
    "engine.startup.wait_busy": (
        "O banco do TrueDiv está em uso por outro programa. Feche esse programa. O TrueDiv continua sozinho quando "
        "o banco for liberado."
    ),
    "engine.startup.wait_full": (
        "Disco cheio: o TrueDiv não consegue abrir. Libere espaço no disco: ele abre sozinho em seguida."
    ),
    "engine.startup.wait_unavailable": (
        "O TrueDiv não conseguiu abrir o banco agora (permissão, disco ou sincronização da pasta). Pause o "
        "OneDrive, o Dropbox ou o antivírus nessa pasta: ele abre sozinho em seguida."
    ),
    "engine.support.disk_full": "Disco cheio: o relatório não foi salvo. Libere espaço ou escolha outro disco.",
    "engine.support.save_failed": "Não foi possível salvar o relatório. Escolha outra pasta.",
    "engine.support.saved": "Relatório salvo em {filename} ({kb} KB).",
    "engine.support.zip_required": "Escolha um arquivo .zip.",
}

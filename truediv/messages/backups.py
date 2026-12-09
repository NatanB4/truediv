MESSAGES = {
    "engine.backup.copied": "Cópia feita: {filename}.",
    "engine.backup.copy_busy": "Não foi possível fazer a cópia agora: banco travado por outro programa.",
    "engine.backup.copy_disk_full": "Não foi possível fazer a cópia agora. Confira o espaço em disco.",
    "engine.backup.copy_failed": "Não foi possível fazer a cópia agora.",
    "engine.backup.copy_reused": "Cópia feita há instantes: {filename}.",
    "engine.backup.damaged": "Cópia danificada: não dá para restaurar.",
    "engine.backup.demo_restored": (
        "Banco restaurado da cópia de {at}. O anterior ficou guardado (demo: nada foi trocado). O motor está "
        "reiniciando."
    ),
    "engine.backup.list_failed": "Não foi possível conferir as cópias agora.",
    "engine.backup.pending_writes": (
        "Restauração não feita: há mapas lidos que ainda não foram gravados (disco cheio ou banco travado), e eles "
        "se perderiam. Libere espaço ou feche o programa que abriu o banco e tente de novo. Nada foi alterado."
    ),
    "engine.backup.restore_apply_failed": (
        "Restauração não feita: não foi possível aplicar a cópia. O banco atual ficou como estava."
    ),
    "engine.backup.restore_busy": (
        "Restauração não feita: banco travado por outro programa. O banco atual ficou como estava."
    ),
    "engine.backup.restore_busy_retry": (
        "Restauração não feita: banco travado por outro programa; nada foi trocado, tente de novo. O banco atual "
        "ficou como estava."
    ),
    "engine.backup.restore_changed": (
        "Restauração não feita: outro programa gravou no banco durante a restauração; nada foi trocado, tente de "
        "novo. O banco atual ficou como estava."
    ),
    "engine.backup.restore_corrupt": (
        "Restauração não feita: cópia corrompida (integrity_check). O banco atual ficou como estava."
    ),
    "engine.backup.restore_empty": "Restauração não feita: cópia vazia. O banco atual ficou como estava.",
    "engine.backup.restore_missing": (
        "Restauração não feita: cópia não encontrada. O banco atual ficou como estava."
    ),
    "engine.backup.restore_save_busy": (
        "Restauração não feita: não foi possível fazer a cópia antes, porque o banco está travado por outro "
        "programa. O banco atual ficou como estava."
    ),
    "engine.backup.restore_save_failed": "Restauração não feita: não foi possível fazer a cópia antes. O banco atual ficou como estava.",
    "engine.backup.restore_temporary": (
        "Restauração não feita: arquivo temporário de uma cópia ou restauração, não uma cópia. O banco atual ficou"
        " como estava."
    ),
    "engine.backup.restore_too_new": (
        "Restauração não feita: cópia de uma versão mais nova do app (esquema {schema} > {supported_schema}). O "
        "banco atual ficou como estava."
    ),
    "engine.backup.restore_confirm": "Escolha uma cópia da lista e confirme a restauração.",
    "engine.backup.restore_failed": "Restauração não feita. O banco atual ficou como estava.",
    "engine.backup.restore_restarting": "A restauração falhou. O motor está reiniciando; confira as cópias.",
    "engine.backup.restored": (
        "Banco restaurado da cópia de {at}. O anterior ficou guardado ({filename}). O motor está reiniciando."
    ),
    "engine.backup.too_new": "Cópia de uma versão mais nova do app: atualize o TrueDiv para restaurar.",
    "engine.backup.unchecked": "Não foi possível conferir esta cópia agora.",
    "engine.recovery.busy": (
        "O banco está ocupado, travado por outro programa. Feche o TrueDiv, pause a sincronização (OneDrive, "
        "Dropbox) ou o antivírus na pasta do banco e tente de novo."
    ),
    "engine.recovery.copy_missing": "Cópia não encontrada em data/backups.",
    "engine.recovery.copy_unreadable": (
        "Não foi possível abrir a cópia escolhida. Escolha outra cópia e tente de novo."
    ),
    "engine.recovery.corrupt_with_copy": (
        "O banco do TrueDiv está corrompido e não abre. Feche o TrueDiv antes de executar um comando. O "
        "banco atual fica guardado.\n"
        "\n"
        "Para restaurar a cópia de {at}, use a linha correspondente ao seu terminal.\n"
        "{restore_command}\n"
        "\n"
        "Para começar um banco novo, use a linha correspondente ao seu terminal.\n"
        "{new_command}"
    ),
    "engine.recovery.corrupt_without_copy": (
        "O banco do TrueDiv está corrompido e não abre. Não há cópia que este app consiga abrir. Feche o "
        "TrueDiv antes de começar um banco novo. O banco atual fica guardado.\n"
        "{new_command}"
    ),
    "engine.recovery.data_folder": "Escolha uma pasta de dados com caminho absoluto fora da pasta do programa.",
    "engine.recovery.disk_full": (
        "Não há espaço para concluir a operação no banco. Libere espaço no disco e tente de novo."
    ),
    "engine.recovery.engine_open": "Feche o TrueDiv antes (o motor está aberto).",
    "engine.recovery.failed": (
        "Não foi possível concluir a operação no banco. Feche o TrueDiv, pause a sincronização (OneDrive, Dropbox) "
        "ou o antivírus na pasta do banco e tente de novo."
    ),
    "engine.recovery.healthy": "O banco de dados está saudável. Reinicie o TrueDiv.",
    "engine.recovery.inaccessible": (
        "Não foi possível acessar o banco com segurança. Feche o TrueDiv, pause a sincronização (OneDrive, Dropbox)"
        " ou o antivírus na pasta do banco e tente de novo."
    ),
    "engine.recovery.migration_backup_invalid": (
        "A cópia de segurança exigida para atualizar o banco falhou na verificação de integridade. "
        "A atualização do banco foi interrompida. Reinicie o TrueDiv para tentar novamente."
    ),
    "engine.recovery.missing_with_copy": (
        "O banco está ausente ou tem 0 bytes. Para recuperar os dados, feche o TrueDiv e restaure a cópia compatível mais recente.\n"
        "{restore_command}\n\nPara começar um banco vazio, feche o TrueDiv e use este comando.\n{new_command}"
    ),
    "engine.recovery.missing_without_copy": (
        "O banco está ausente ou tem 0 bytes e nenhuma cópia pode ser aberta por esta versão. "
        "Para começar um banco vazio, feche o TrueDiv e use este comando.\n{new_command}"
    ),
    "engine.recovery.newer_with_copy": (
        "O banco do TrueDiv é de uma versão mais nova do app. Instale a versão mais nova do TrueDiv ou "
        "feche o app antes de executar um comando. O banco atual fica guardado.\n"
        "\n"
        "Para restaurar a cópia de {at}, use a linha correspondente ao seu terminal.\n"
        "{restore_command}\n"
        "\n"
        "Para começar um banco novo, use a linha correspondente ao seu terminal.\n"
        "{new_command}"
    ),
    "engine.recovery.newer_without_copy": (
        "O banco do TrueDiv é de uma versão mais nova do app. Não há cópia que este app consiga abrir. "
        "Instale a versão mais nova do TrueDiv ou feche o app antes de começar um banco novo. O banco atual"
        " fica guardado.\n"
        "{new_command}"
    ),
    "engine.recovery.no_copy": "Não há cópia que este app consiga abrir.",
    "engine.recovery.restore_failed": (
        "Operação de restauração não feita. Feche o TrueDiv, pause a sincronização (OneDrive, Dropbox) ou o "
        "antivírus na pasta do banco e tente de novo."
    ),
    "engine.recovery.write_incomplete": (
        "Não foi possível concluir a última gravação do banco e nada foi trocado. Tente de novo."
    ),
}

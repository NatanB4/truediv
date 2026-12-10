"""Localized capture warnings recorded alongside map confidence reason codes."""

WARNINGS = {
    "blank_cells": {
        "en": 'the capture was incomplete',
        "pt-BR": 'a leitura veio incompleta',
        "ja": '読み取りが不完全でした',
    },
    "unread_items": {
        "en": "some valuable items weren't read",
        "pt-BR": 'há itens de valor sem leitura',
        "ja": '読み取れなかった価値のあるアイテムがあります',
    },
    "unique_reader_off": {
        "en": 'the unique item reader is unavailable',
        "pt-BR": 'o leitor de únicos está indisponível',
        "ja": 'ユニークアイテムの読み取り機能が利用できません',
    },
    "no_base": {
        "en": 'no valid inventory capture was made before the map',
        "pt-BR": 'faltou uma leitura válida do inventário antes do mapa',
        "ja": 'マップに入る前の有効なインベントリ読み取りがありません',
    },
    "base_lost_on_restart": {
        "en": 'the baseline was unavailable after TrueDiv restarted',
        "pt-BR": 'a base ficou indisponível após reiniciar o TrueDiv',
        "ja": 'TrueDiv の再起動後に基準を利用できなかったためです',
    },
    "return_mismatch": {
        "en": "the return capture didn't match the following capture",
        "pt-BR": 'a volta não bateu com a leitura seguinte',
        "ja": '帰還時の読み取りが次の読み取りと一致しませんでした',
    },
    "return_unproven": {
        "en": 'the items from the return could not be confirmed',
        "pt-BR": 'não foi possível confirmar os itens da volta',
        "ja": '帰還時のアイテムを確認できませんでした',
    },
    "tooltip_covered": {
        "en": 'Return not captured',
        "pt-BR": 'Volta não lida',
        "ja": '帰還時の読み取りなし',
    },
    "tooltip_partial": {
        "en": 'Partial profit',
        "pt-BR": 'Lucro parcial',
        "ja": '部分的な利益',
    },
}

# Singular and plural warning text from the desktop confidence labels.
CONFIDENCE_WARNINGS = {
    "stack_unverified": {
        "en": ('Older inventory capture could not verify the stack gain', 'Older inventory captures could not verify the stack gains'),
        "pt-BR": ('Uma leitura antiga não permite confirmar o ganho da pilha', 'Leituras antigas não permitem confirmar o ganho das pilhas'),
        "ja": ('古いインベントリの読み取りではスタックの増加分を確認できません', '古いインベントリの読み取りではスタックの増加分を確認できません'),
    },
    "unreadable": {
        "en": (
            '{n} unreadable map excluded from the total',
            '{n} unreadable maps excluded from the total',
        ),
        "pt-BR": (
            '{n} mapa ilegível fora da soma',
            '{n} mapas ilegíveis fora da soma',
        ),
        "ja": (
            '{n} 件の読み取れないマップは合計の対象外です',
            '{n} 件の読み取れないマップは合計の対象外です',
        ),
    },
    "unknown_cells": {
        "en": (
            '{n} unread item to review',
            '{n} unread items to review',
        ),
        "pt-BR": (
            '{n} item não lido a conferir',
            '{n} itens não lidos a conferir',
        ),
        "ja": (
            '{n} 個の未読み取りアイテムを確認してください',
            '{n} 個の未読み取りアイテムを確認してください',
        ),
    },
    "no_base": {
        "en": (
            'A valid inventory capture was missing before the map or on return.',
            'A valid inventory capture was missing before the map or on return.',
        ),
        "pt-BR": (
            'Faltou uma leitura válida do inventário antes do mapa ou na volta.',
            'Faltou uma leitura válida do inventário antes do mapa ou na volta.',
        ),
        "ja": (
            'マップ入場前または帰還時の有効なインベントリ読み取りがありません。',
            'マップ入場前または帰還時の有効なインベントリ読み取りがありません。',
        ),
    },
    "tooltip_partial": {
        "en": (
            'Loot for an entry is partial: a game tooltip covered cells on return from the map and they were not checked',
            'Loot for an entry is partial: a game tooltip covered cells on return from the map and they were not checked',
        ),
        "pt-BR": (
            'O loot de uma entrada é parcial: um tooltip do jogo cobriu células na volta do mapa e elas não foram conferidas',
            'O loot de uma entrada é parcial: um tooltip do jogo cobriu células na volta do mapa e elas não foram conferidas',
        ),
        "ja": (
            '帰還時にゲーム内のツールチップでセルが隠れ、確認できなかったため、その入場の戦利品は一部のみです',
            '帰還時にゲーム内のツールチップでセルが隠れ、確認できなかったため、その入場の戦利品は一部のみです',
        ),
    },
    "consumption_pending": {
        "en": (
            'Consumed quantity to confirm',
            '{n} maps with a consumed quantity to confirm',
        ),
        "pt-BR": (
            'Quantidade do consumo a confirmar',
            '{n} mapas com quantidade do consumo a confirmar',
        ),
        "ja": (
            '消費数の確認が必要です',
            '消費数の確認が必要なマップ {n} 件',
        ),
    },
    "mostly_unpriced": {
        "en": (
            'More than half the loot is unpriced: map profit is unknown',
            '{n} maps with more than half of the loot unpriced',
        ),
        "pt-BR": (
            'Mais da metade do loot sem cotação: o lucro do mapa não se sabe',
            '{n} mapas com mais da metade do loot sem cotação',
        ),
        "ja": (
            '戦利品の過半数に価格がないため、マップの利益は不明です',
            '戦利品の過半数に価格がないマップ {n} 件',
        ),
    },
    "stale_base": {
        "en": (
            'Old baseline. Loot may include items that were already in your inventory.',
            '{n} entries with an old baseline',
        ),
        "pt-BR": (
            'Base antiga. O loot pode incluir itens que já estavam no inventário.',
            '{n} entradas com base antiga',
        ),
        "ja": (
            '基準が古いため、元から持っていたアイテムも戦利品に含まれる場合があります。',
            '古い基準を使った入場 {n} 件',
        ),
    },
    "estimated_counts": {
        "en": ("Stack counts were read at an inventory size that has yet to be validated",) * 2,
        "pt-BR": ("As quantidades das pilhas foram lidas em um tamanho de inventário ainda não validado",) * 2,
        "ja": ("未検証のインベントリサイズでスタックの個数を読み取りました",) * 2,
    },
    "damaged": {
        "en": (
            '{n} map with an unreadable saved field: profit is counted, other figures may change',
            '{n} maps with an unreadable saved field: profit is counted, other figures may change',
        ),
        "pt-BR": (
            '{n} mapa com um campo gravado ilegível: o lucro conta, os outros números podem mudar',
            '{n} mapas com um campo gravado ilegível: o lucro conta, os outros números podem mudar',
        ),
        "ja": (
            '{n} 件の保存項目が読み取れないマップ：利益は集計されますが、ほかの数値は変わる場合があります',
            '{n} 件の保存項目が読み取れないマップ：利益は集計されますが、ほかの数値は変わる場合があります',
        ),
    },
    "league_unconfirmed": {
        "en": (
            "League wasn't confirmed during the map: prices may be from another league",
            '{n} maps run without a confirmed league: prices may be from another league',
        ),
        "pt-BR": (
            'Liga não confirmada na hora do mapa: os preços podem ser de outra liga',
            '{n} mapas feitos sem a liga confirmada: os preços podem ser de outra liga',
        ),
        "ja": (
            'マップのプレイ時にリーグが未確認でした。価格が別リーグのものかもしれません',
            'リーグ未確認のマップ {n} 件：価格が別リーグのものかもしれません',
        ),
    },
    "unpriced": {
        "en": (
            '{n} unpriced item: excluded from the total (not worth 0)',
            '{n} unpriced items: excluded from the total (not worth 0)',
        ),
        "pt-BR": (
            '{n} item sem cotação: fora da soma (não valem 0)',
            '{n} itens sem cotação: fora da soma (não valem 0)',
        ),
        "ja": (
            '{n} 個の価格なしのアイテム：合計の対象外です（価値が 0 という意味ではありません）',
            '{n} 個の価格なしのアイテム：合計の対象外です（価値が 0 という意味ではありません）',
        ),
    },
    "unnamed_unique": {
        "en": (
            '{n} unnamed unique: excluded from the total until you select the name',
            '{n} unnamed uniques: excluded from the total until you select the name',
        ),
        "pt-BR": (
            '{n} único sem nome: fora da soma até você escolher o nome',
            '{n} únicos sem nome: fora da soma até você escolher o nome',
        ),
        "ja": (
            '{n} 個の名前未確定のユニークアイテム：名前を選ぶまで合計の対象外です',
            '{n} 個の名前未確定のユニークアイテム：名前を選ぶまで合計の対象外です',
        ),
    },
    "cost_unpriced": {
        "en": (
            '{n} unpriced cost item: the cost is understated',
            '{n} unpriced cost items: the cost is understated',
        ),
        "pt-BR": (
            '{n} item do custo sem cotação: o custo ficou menor do que é',
            '{n} itens do custo sem cotação: o custo ficou menor do que é',
        ),
        "ja": (
            '{n} 個の価格なしのコストアイテム：実際のコストは表示額より高くなります',
            '{n} 個の価格なしのコストアイテム：実際のコストは表示額より高くなります',
        ),
    },
    "wide_range": {
        "en": (
            '{n} item with an uncertain price (price range unusually wide for its source)',
            '{n} items with uncertain prices (price ranges unusually wide for their sources)',
        ),
        "pt-BR": (
            '{n} item com preço incerto (faixa de preço muito ampla para a fonte)',
            '{n} itens com preço incerto (faixas de preço muito amplas para suas fontes)',
        ),
        "ja": (
            '{n} 個の価格が不確かなアイテム（取得元の通常の価格帯より幅が大きい）',
            '{n} 個の価格が不確かなアイテム（取得元の通常の価格帯より幅が大きい）',
        ),
    },
    "damaged_price": {
        "en": ('{n} item with incomplete saved price data', '{n} items with incomplete saved price data'),
        "pt-BR": ('{n} item com preço salvo incompleto', '{n} itens com preços salvos incompletos'),
        "ja": ('保存された価格情報が不完全なアイテム {n} 個', '保存された価格情報が不完全なアイテム {n} 個'),
    },
    "range_unknown": {
        "en": ('{n} item without a price range', '{n} items without a price range'),
        "pt-BR": ('{n} item sem faixa de preço', '{n} itens sem faixa de preço'),
        "ja": ('価格帯が不明なアイテム {n} 個', '価格帯が不明なアイテム {n} 個'),
    },
    "outside_range": {
        "en": ('{n} item priced outside its quoted range', '{n} items priced outside their quoted ranges'),
        "pt-BR": ('{n} item com preço fora da faixa da cotação', '{n} itens com preço fora da faixa da cotação'),
        "ja": ('価格が提示された価格帯の外にあるアイテム {n} 個', '価格が提示された価格帯の外にあるアイテム {n} 個'),
    },
    "low_volume": {
        "en": ('{n} item with low market activity or invalid liquidity data',
               '{n} items with low market activity or invalid liquidity data'),
        "pt-BR": ('{n} item com pouca atividade no mercado ou dados de liquidez inválidos',
                  '{n} itens com pouca atividade no mercado ou dados de liquidez inválidos'),
        "ja": ('市場の取引が少ないか、流動性データが無効なアイテム {n} 個',
               '市場の取引が少ないか、流動性データが無効なアイテム {n} 個'),
    },
    "dismissed": {
        "en": (
            '{n} dismissed notice by you',
            '{n} dismissed notices by you',
        ),
        "pt-BR": (
            '{n} aviso dispensado por você',
            '{n} avisos dispensados por você',
        ),
        "ja": (
            '{n} 件の非表示にした通知（ご自身の操作）',
            '{n} 件の非表示にした通知（ご自身の操作）',
        ),
    },
    "manual_base": {
        "en": (
            'Manually selected baseline',
            'Manually selected baseline',
        ),
        "pt-BR": (
            'Base escolhida à mão',
            'Base escolhida à mão',
        ),
        "ja": (
            '手動で選んだ基準',
            '手動で選んだ基準',
        ),
    },
}

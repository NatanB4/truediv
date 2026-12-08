import assert from "node:assert/strict";
import { before, test } from "node:test";
import { engineMessageText } from "../overlay/src/engineTexts.js";
import { setLanguage } from "../overlay/src/i18n/index.js";
import { renderer } from "./render_kit.mjs";

let draw;
before(async () => {
  draw = await renderer({
    Detail: "dashboard/ItemDetail.vue",
    Loot: "dashboard/LootPanel.vue",
    Receipt: "dashboard/SessionReceipt.vue",
    Review: "dashboard/RunCheck.vue",
  });
});

const priced = {
  id: "regal",
  name: "Regal Orb",
  category: "Currency",
  quantity: 4,
  unit: 0.00055,
  total: 0.0022,
  unpriced: 0,
};
const lot = (unit, source, firm) => ({ quantity: 4, unit, source, firm });
const damaged = { reason: "damaged_price", price_reasons: ["damaged_price"] };
const noSource = {
  ...priced,
  ...damaged,
  recorded: true,
  quotes: [lot(priced.unit, "none", false)],
};
const incomplete = { ...priced, ...damaged, recorded: false, quotes: [] };
const absent = { ...priced, recorded: false, quotes: [] };
const firm = {
  ...priced,
  recorded: true,
  quotes: [lot(priced.unit, "ninja", true)],
};
const unpriced = {
  ...priced,
  unit: null,
  total: 0,
  unpriced: 4,
  recorded: true,
  quotes: [lot(null, "none", false)],
};
const locales = [
  {
    locale: "pt-BR",
    reset: "A base desta entrada voltou ao modo automático.",
    missing:
      "Faltou uma leitura válida do inventário antes do mapa ou na volta.",
    pending: "1 item não lido a conferir",
    noSource: "Preço incerto · incluído na soma",
    incomplete: "Preço salvo incompleto · incluído na soma",
    absent: "Fonte da cotação não registrada.",
    excluded: /fora (da soma|do total)/,
    amount: "0,0022",
    warning: "Preço incerto",
  },
  {
    locale: "en",
    reset: "This entry is back in automatic baseline mode.",
    missing:
      "A valid inventory capture was missing before the map or on return.",
    pending: "1 unread item to review",
    noSource: "Uncertain price · included in the total",
    incomplete: "Incomplete saved price · included in the total",
    absent: "Price source not recorded.",
    excluded: /excluded from the total/,
    amount: "0.0022",
    warning: "Uncertain price",
  },
  {
    locale: "ja",
    reset: "この入場の基準を自動設定に戻しました。",
    missing:
      "マップ入場前または帰還時の有効なインベントリ読み取りがありません。",
    pending: "1 個の未読み取りアイテムを確認してください",
    noSource: "価格が不確か · 合計に含まれます",
    incomplete: "保存された価格情報が不完全 · 合計に含まれます",
    absent: "価格の取得元は記録されていません。",
    excluded: /合計の対象外/,
    amount: "0.0022",
    warning: "価格が不確か",
  },
];

for (const copy of locales) {
  test(`baseline reset and review text matches saved, empty and pending loot in ${copy.locale}`, async (context) => {
    context.after(() => setLanguage("pt-BR"));
    setLanguage(copy.locale);
    for (const code of ["base_reset", "base_cleared"]) {
      assert.equal(
        engineMessageText({ code: `engine.quality.${code}`, params: {} }),
        copy.reset,
      );
    }
    const reason = (code) => ({ code, count: 1 });
    for (const [value, pending] of [
      [3, false],
      [0, false],
      [3, true],
    ]) {
      const run = {
        started_at: "2026-12-07T14:00:00+00:00",
        seed: 1,
        loot_divine: value,
        entries: 1,
        confidence: {
          level: "unknown",
          reasons: [
            reason("no_base"),
            ...(pending ? [reason("unknown_cells")] : []),
          ],
        },
      };
      const { text } = await draw("Review", { run }, copy.locale);
      assert.ok(text.includes(copy.missing), text);
      assert.equal(text.includes(copy.pending), pending, text);
      assert.doesNotMatch(text, copy.excluded);
    }
  });

  test(`saved quote labels match rendered loot and receipt amounts in ${copy.locale}`, async () => {
    for (const [item, detail, uncertain] of [
      [noSource, copy.noSource, true],
      [incomplete, copy.incomplete, true],
      [absent, copy.absent, false],
      [firm, "poe.ninja", false],
      [unpriced, copy.excluded, false],
    ]) {
      const receipt = {
        session: { id: 1, name: "Test" },
        compare: {},
        loot_divine: item.total,
        profit_divine: item.total,
        cost_divine: 0,
        unpriced_items: item.unpriced ? 1 : 0,
        top_drop: item,
      };
      const detailView = await draw("Detail", { item }, copy.locale);
      const loot = await draw("Loot", { items: [item] }, copy.locale);
      const slip = await draw("Receipt", { receipt }, copy.locale);
      if (detail instanceof RegExp) assert.match(detailView.text, detail);
      else assert.ok(detailView.text.includes(detail), detailView.text);
      for (const view of [detailView, loot, slip]) {
        const rendered = view.text + view.html;
        assert.equal(
          copy.excluded.test(rendered),
          item.unit == null,
          view.text,
        );
      }
      if (item.unit != null) {
        for (const view of [detailView, loot, slip])
          assert.ok(view.text.includes(copy.amount), view.text);
      }
      assert.equal(loot.text.includes(copy.warning), uncertain, loot.text);
      assert.equal(slip.text.includes(copy.warning), uncertain, slip.text);
      if (uncertain)
        assert.ok(loot.html.includes(detail), loot.html.slice(0, 800));
    }

    const mixed = {
      ...noSource,
      quantity: 8,
      unpriced: 4,
      quotes: [...unpriced.quotes, ...noSource.quotes],
    };
    const detail = await draw("Detail", { item: mixed }, copy.locale);
    assert.ok(detail.text.includes(copy.noSource));
    assert.match(detail.text, copy.excluded);
    assert.ok(detail.text.includes(copy.amount));
    const mixedLoot = await draw("Loot", { items: [mixed] }, copy.locale);
    assert.ok(mixedLoot.html.includes(copy.noSource));

    const emptyReceipt = {
      session: { id: 1, name: "Test" },
      compare: {},
      maps: 0,
      loot_divine: 0,
      profit_divine: 0,
      cost_divine: 0,
    };
    for (const view of [
      await draw("Loot", {}, copy.locale),
      await draw("Receipt", { receipt: emptyReceipt }, copy.locale),
    ]) {
      assert.doesNotMatch(view.text, copy.excluded);
      assert.ok(!view.text.includes(copy.warning));
    }
  });
}

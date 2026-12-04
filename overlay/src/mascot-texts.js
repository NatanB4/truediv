// Catalog keys for Breu's lines used by the UI.
// The logic in mascot.js just draws a variant without repeating the last one for the trigger.
export const MASCOT_NAME = 'Breu';

export const TIP_LINE_KEYS = {
  'loot-base': ['mascot.speech.loot-base.1', 'mascot.speech.loot-base.2', 'mascot.speech.loot-base.3'],
  'stale-baseline': ['mascot.speech.stale-baseline.1', 'mascot.speech.stale-baseline.2', 'mascot.speech.stale-baseline.3'],
  'multi-entry': ['mascot.speech.multi-entry.1', 'mascot.speech.multi-entry.2', 'mascot.speech.multi-entry.3'],
  'inventory-unread': ['mascot.speech.inventory-unread.1', 'mascot.speech.inventory-unread.2', 'mascot.speech.inventory-unread.3'],
  'new-session': ['mascot.speech.new-session.1', 'mascot.speech.new-session.2', 'mascot.speech.new-session.3'],
  'inventory-full': ['mascot.speech.inventory-full.1', 'mascot.speech.inventory-full.2'],
  jackpot: ['mascot.speech.jackpot.1', 'mascot.speech.jackpot.2', 'mascot.speech.jackpot.3'],
  loss: ['mascot.speech.loss.1', 'mascot.speech.loss.2', 'mascot.speech.loss.3'],
};

// Pose for each trigger (speech table). A loss uses `idle` on purpose.
export const TIP_POSES = {
  'loot-base': 'tip',
  'stale-baseline': 'alert',
  'multi-entry': 'tip',
  'inventory-unread': 'alert',
  'new-session': 'tip',
  'inventory-full': 'alert',
  jackpot: 'happy',
  loss: 'idle',
};

// Short name for each type, used in "Don't show again" and in settings.
export const TIP_LABEL_KEYS = {
  'loot-base': 'overlay.mascot.tip.baseline',
  'stale-baseline': 'overlay.mascot.tip.staleBaseline',
  'multi-entry': 'overlay.mascot.tip.multiEntry',
  'inventory-unread': 'overlay.mascot.tip.unreadInventory',
  'new-session': 'overlay.mascot.tip.newSession',
  'inventory-full': 'overlay.mascot.tip.fullInventory',
  jackpot: 'overlay.mascot.tip.jackpot',
  loss: 'overlay.mascot.tip.loss',
};

// Dashboard first-session guide (docs/mascote-guia.md). Each step: up to two bubbles,
// Breu's pose and gesture, and the targeted element in each bubble (`data-guide`; null = no
// highlight, Breu in the center). If there are no maps yet, `fallback` changes the target.
export const GUIDE_STEPS = [
  {
    id: 'hello',
    lineKeys: ['mascot.guide.hello.1', 'mascot.guide.hello.2'],
    pose: 'tip',
    gesture: 'tip-wave',
    sound: 'meow',
    targets: [null, null],
  },
  {
    id: 'loot',
    lineKeys: ['mascot.guide.loot.1', 'mascot.guide.loot.2'],
    pose: 'tip',
    targets: ['loot', 'loot'],
  },
  {
    id: 'session',
    lineKeys: ['mascot.guide.session.1', 'mascot.guide.session.2'],
    pose: 'tip',
    gesture: 'tilt',
    targets: ['session', 'strategies'],
  },
  {
    id: 'overlay',
    lineKeys: ['mascot.guide.overlay.1', 'mascot.guide.overlay.2'],
    pose: 'happy',
    targets: ['overlay', 'overlay'],
  },
  {
    id: 'trust',
    lineKeys: ['mascot.guide.trust.1', 'mascot.guide.trust.2'],
    pose: 'alert',
    targets: ['cost', 'cost'],
    fallback: 'cost-header',
  },
  {
    id: 'hide',
    lineKeys: ['mascot.guide.hide.1', 'mascot.guide.hide.2'],
    pose: 'idle',
    still: 'ok',
    targets: ['settings', 'settings'],
  },
];

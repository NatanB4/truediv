// Classes shared by dashboard panels.
export const actionButton = 'px-2 rounded-md text-slate-300 hover:text-white hover:bg-white/10';
export const chip = 'px-3 rounded-md ring-1 ring-white/10 text-slate-300 hover:bg-white/[0.06] transition-colors';

export const pill = (on) => [
  'h-7 px-3 rounded-md text-[12px] transition-colors',
  on ? 'bg-gold/20 text-gold' : 'bg-white/[0.06] text-slate-300 hover:bg-white/10',
];

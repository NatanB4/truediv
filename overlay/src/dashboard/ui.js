// Classes compartilhadas pelos painéis da dashboard.
export const pill = (on) => [
  'h-7 px-3 rounded-md text-[12px] transition-colors',
  on ? 'bg-gold/20 text-gold' : 'bg-white/[0.06] text-slate-300 hover:bg-white/10',
];

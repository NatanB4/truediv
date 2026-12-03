// Estado ao vivo da dashboard antes da primeira mensagem `state` do motor.
export function initialLive() {
  return {
    alive: false,
    location: 'unknown',
    runs: [],
    session: null,
    inventory_value: null,
    inventory_unpriced: false,
    divine_icon: null,
    message: '',
    profiles: [],
    active_profile: null,
    map_stock: null,
    exalted_per_divine: 1,
    price_source: 'ninja',
    prices: null,
    league: null,
    stats: null,
    session_info: null,
    session_prompt: null,
    session_resumed: null,
  };
}

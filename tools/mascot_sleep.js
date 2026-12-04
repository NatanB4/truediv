// Breu sleeping curled up and opening his eyes as he wakes.
module.exports = function sleepFrames({ layer, put, rows, FX, SHADOW }) {
  // Sleeping curled up: head on the left, body in a mound, tail curled in front.
  const CURL = rows(
    [
    '..h....h................',
    '.hkh..hkh.hhhhhhh.......',
    '.hkqhhkqkhkkkkkkkhh.....',
    'hkkkkkkkkkkkkkkkkkkho...',
    'hkkkkkkkkkkkkkkkkkkkko..',
    'hkkkkkkkkkkkkkkkkkkkko..',
    'okkkkkppkkkkkkkkkkkkkko.',
    'okkkkkkkkkkkksssskkkkko.',
    '.okkkkkkkkkssskkkkkkkko.',
    '..okkkkkkkkkkkkkkkkkko..',
    '...oooooooooooooooooo...',
    ],
    12,
  );
  // Breathing: the top of the mound rises half a pixel and then one full pixel.
  const BREATH = {
    0: [],
    0.5: [[12, 11, 'HHHHH'], [13, 10, 'hoooooh']],
    1: [[12, 11, 'hhhhh'], [13, 10, 'hkkkkkh']],
  };
  const EYES_SHUT = [[17, 3, 'aaa'], [17, 8, 'aaa']];
  const EYES_OPEN = [[16, 3, 'wyy'], [17, 3, 'yka'], [16, 8, 'wyy'], [17, 8, 'yka']];

  return (fx, breath, open = false) => [
    ['shadow', layer(SHADOW.wide)],
    ['cat', put(layer(CURL), BREATH[breath])],
    ['eyes', layer(open ? EYES_OPEN : EYES_SHUT)],
    ...(fx ? [['fx', layer(FX[fx])]] : []),
  ];
};

<script setup>
import { computed } from 'vue';
import archiveSvg from '../assets/icons/pixel/archive.svg?raw';
import arrowDownCircleSvg from '../assets/icons/pixel/arrow-down-circle.svg?raw';
import bellSvg from '../assets/icons/pixel/bell.svg?raw';
import cameraSvg from '../assets/icons/pixel/camera.svg?raw';
import checkSvg from '../assets/icons/pixel/check.svg?raw';
import checkboxOnSvg from '../assets/icons/pixel/checkbox-on.svg?raw';
import circleQuestionSvg from '../assets/icons/pixel/circle-question.svg?raw';
import clockSvg from '../assets/icons/pixel/clock.svg?raw';
import closeSvg from '../assets/icons/pixel/close.svg?raw';
import coinsSvg from '../assets/icons/pixel/coins.svg?raw';
import colorsSwatchSvg from '../assets/icons/pixel/colors-swatch.svg?raw';
import databaseSvg from '../assets/icons/pixel/database.svg?raw';
import eyeSvg from '../assets/icons/pixel/eye.svg?raw';
import eyeOffSvg from '../assets/icons/pixel/eye-off.svg?raw';
import minusBoxSvg from '../assets/icons/pixel/minus-box.svg?raw';
import searchSvg from '../assets/icons/pixel/search.svg?raw';
import settingsCogSvg from '../assets/icons/pixel/settings-cog.svg?raw';
import shieldSvg from '../assets/icons/pixel/shield.svg?raw';
import sparklesSvg from '../assets/icons/pixel/sparkles.svg?raw';
import squareAlertSvg from '../assets/icons/pixel/square-alert.svg?raw';
import volume2Svg from '../assets/icons/pixel/volume-2.svg?raw';
import warningDiamondSvg from '../assets/icons/pixel/warning-diamond.svg?raw';

const ICONS = {
  archive: archiveSvg,
  'arrow-down-circle': arrowDownCircleSvg,
  bell: bellSvg,
  camera: cameraSvg,
  check: checkSvg,
  'checkbox-on': checkboxOnSvg,
  'circle-question': circleQuestionSvg,
  clock: clockSvg,
  close: closeSvg,
  coins: coinsSvg,
  'colors-swatch': colorsSwatchSvg,
  database: databaseSvg,
  eye: eyeSvg,
  'eye-off': eyeOffSvg,
  'minus-box': minusBoxSvg,
  search: searchSvg,
  'settings-cog': settingsCogSvg,
  shield: shieldSvg,
  sparkles: sparklesSvg,
  'square-alert': squareAlertSvg,
  'volume-2': volume2Svg,
  'warning-diamond': warningDiamondSvg,
};

const props = defineProps({
  name: { type: String, required: true },
});

const paths = computed(() => {
  const raw = ICONS[props.name] || '';
  return [...raw.matchAll(/d="([^"]+)"/g)].map((m) => m[1]);
});
</script>

<template>
  <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="currentColor" shape-rendering="crispEdges">
    <path v-for="(d, idx) in paths" :key="idx" :d="d" />
  </svg>
</template>

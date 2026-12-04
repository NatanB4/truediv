import { createApp, watchEffect } from 'vue';
import App from './App.vue';
import Dashboard from './dashboard/Dashboard.vue';
import { language, t } from './i18n/index.js';
import { useSettings } from './settings.js';
import './style.css';
import './ds12.css'; // after style.css: the designer's CSS wins ties
import './profit-effects.css';

// The same page serves the overlay and the dashboard (index.html#dashboard).
const isDashboard = window.location.hash === '#dashboard';
useSettings();
watchEffect(() => {
  document.documentElement.lang = language.value;
  document.title = isDashboard ? t('electron.dashboardWindow.title') : 'TrueDiv';
  window.truediv?.setLanguage?.(language.value);
});
createApp(isDashboard ? Dashboard : App).mount('#app');

import { createApp, watchEffect } from 'vue';
import App from './App.vue';
import Dashboard from './dashboard/Dashboard.vue';
import { language, t } from './i18n/index.js';
import { useSettings } from './settings.js';
import './style.css';
import './ds12.css'; // depois do style.css: é o CSS do designer que vale em caso de empate
import './profit-effects.css';

// A mesma página serve o overlay e a dashboard (index.html#dashboard).
const isDashboard = window.location.hash === '#dashboard';
useSettings();
watchEffect(() => {
  document.documentElement.lang = language.value;
  document.title = isDashboard ? t('electron.dashboardWindow.title') : 'TrueDiv';
  window.truediv?.setLanguage?.(language.value);
});
createApp(isDashboard ? Dashboard : App).mount('#app');

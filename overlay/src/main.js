import { createApp } from 'vue';
import App from './App.vue';
import Dashboard from './dashboard/Dashboard.vue';
import './style.css';
import './ds12.css'; // depois do style.css: é o CSS do designer que vale em caso de empate
import './profit-effects.css';

// A mesma página serve o overlay e a dashboard (index.html#dashboard).
createApp(window.location.hash === '#dashboard' ? Dashboard : App).mount('#app');

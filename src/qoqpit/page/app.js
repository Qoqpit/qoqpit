// The page: the API client, the sidebar and the main area, put together.

import { KernelClient, apiAddress } from './api.js';
import { MainArea } from './main-area.js';
import { Sidebar, TOPICS } from './sidebar.js';

const THEMES = [['system', 'System'], ['light', 'Light'], ['dark', 'Dark']];

const kernel = new KernelClient({ url: apiAddress(location), topics: TOPICS });
const main = new MainArea(document.body);
const sidebar = new Sidebar({
  kernel,
  root: document.body,
  storage: localStorage,
  onChoose: (session) => main.show(session),
});

const connection = document.getElementById('connection');
kernel.onStatus((status) => {
  connection.hidden = status !== 'unreachable';
  connection.textContent = 'The kernel cannot be reached. Connecting again…';
  document.body.dataset.connection = status;
});

const theme = document.getElementById('theme');
function drawThemes() {
  const current = document.documentElement.dataset.themeChoice;
  theme.replaceChildren(...THEMES.map(([value, label]) => {
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = label;
    button.setAttribute('role', 'radio');
    button.setAttribute('aria-checked', String(value === current));
    button.addEventListener('click', () => {
      localStorage.setItem('qoqpit.theme', value);
      document.dispatchEvent(new Event('qoqpit:theme'));
      drawThemes();
    });
    return button;
  }));
}

drawThemes();
main.show(null);
sidebar.draw();
kernel.start();

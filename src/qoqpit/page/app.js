// The page: the API client, the sidebar, the main area with its chat and terminal views,
// and the settings, put together.

import { KernelClient, apiAddress, deviceId, pageStorage } from './api.js';
import { followAppearance } from './appearance.js';
import { ChatView } from './chat.js';
import { CHAT_TOPICS } from './chat-model.js';
import { MainArea } from './main-area.js';
import { SETTINGS_TOPICS, SettingStore } from './settings-store.js';
import { SettingsWindow } from './settings-window.js';
import { Sidebar, TOPICS } from './sidebar.js';
import { TERMINAL_TOPICS, TerminalView } from './terminal.js';

const storage = pageStorage();
const device = deviceId(storage);
const kernel = new KernelClient({
  url: apiAddress(location),
  topics: [...TOPICS, ...CHAT_TOPICS, ...SETTINGS_TOPICS, ...TERMINAL_TOPICS],
  device,
});
const store = new SettingStore({ kernel, device });
followAppearance(store, storage);
const settings = new SettingsWindow({ store, root: document.body, opener: document.getElementById('open-settings') });
const chat = new ChatView({
  kernel,
  root: document.getElementById('chat'),
  storage,
  nameOf: (id) => sidebar.list.get(id)?.name ?? null,
});
const terminal = new TerminalView({ kernel, root: document.getElementById('terminal') });
const main = new MainArea({ root: document.body, storage, chat, terminal });
const sidebar = new Sidebar({
  kernel,
  root: document.body,
  storage,
  onChoose: (session) => main.show(session, sidebar.harnesses ?? []),
});

const connection = document.getElementById('connection');
kernel.onStatus((status) => {
  connection.hidden = status !== 'unreachable';
  connection.textContent = 'The kernel cannot be reached. Connecting again…';
  document.body.dataset.connection = status;
});

main.show(null);
sidebar.draw();
kernel.start();

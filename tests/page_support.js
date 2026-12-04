// For the page's unit tests: a WebSocket the test plays the kernel's side of, and a
// client of the page's API on it, whose delays the test runs by hand.

import { KernelClient } from '/api.js';
import { Sidebar } from '/sidebar.js';
import { TERMINAL_TOPICS, TerminalView, toBase64, typedText } from '/terminal.js';

export const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

export class FakeSocket {
  constructor(url) {
    this.url = url;
    this.sent = [];
  }

  send(text) {
    this.sent.push(JSON.parse(text));
  }

  open() {
    this.onopen();
  }

  reply(result, id = this.sent.at(-1).id) {
    this.onmessage({ data: JSON.stringify({ jsonrpc: '2.0', id, result }) });
  }

  fail(error, id = this.sent.at(-1).id) {
    this.onmessage({ data: JSON.stringify({ jsonrpc: '2.0', id, error }) });
  }

  event(topic, sequence, payload) {
    const params = { topic, sequence, payload };
    this.onmessage({ data: JSON.stringify({ jsonrpc: '2.0', method: 'kernel.event', params }) });
  }

  notify(method, params) {
    this.onmessage({ data: JSON.stringify({ jsonrpc: '2.0', method, params }) });
  }

  close() {
    this.onclose();
  }
}

export function fakeKernel(topics = ['kernel.sessions.changed'], device = null) {
  const sockets = [];
  const waits = [];
  const log = [];
  const client = new KernelClient({
    url: 'ws://kernel.test/api/v1/ws',
    topics,
    device,
    open: (url) => {
      const socket = new FakeSocket(url);
      sockets.push(socket);
      return socket;
    },
    later: (run, delay) => waits.push({ run, delay }),
  });
  client.onReady((ready) => log.push(['ready', ready.reload]));
  client.onStatus((status) => log.push(['status', status]));
  for (const topic of topics) client.on(topic, (payload) => log.push(['event', topic, payload]));
  return { client, sockets, waits, log, socket: () => sockets.at(-1) };
}

// The real sidebar in the page's own layout, on a fake kernel; `rows` reads what it shows.
export async function fakeSidebar() {
  const layout = new DOMParser().parseFromString(await (await fetch('/index.html')).text(), 'text/html');
  document.body.replaceChildren(...layout.body.children);
  const kernel = fakeKernel(['kernel.sessions.changed', 'kernel.sessions.removed']);
  const stored = new Map();
  const storage = { getItem: (key) => stored.get(key) ?? null, setItem: (key, value) => stored.set(key, value) };
  const sidebar = new Sidebar({ kernel: kernel.client, root: document.body, storage, onChoose: () => {} });
  const rows = () => [...document.querySelectorAll('.row')].map(
    (row) => `${row.querySelector('.row-name').textContent}:${row.querySelector('.state').textContent}`
      + `:${row.querySelector('.harness').textContent}:${row.querySelector('.place').textContent}`,
  );
  const sent = () => kernel.socket().sent.map((request) => request.method);
  return { kernel, sidebar, rows, sent };
}

// The terminal view in a room of its own, on a fake kernel that is connected. `notice`
// reads what the view says, `sent` the requests of a method on the connection, and
// `output` gives the view a notification of its terminal `name`.
export async function fakeTerminalView() {
  const root = document.createElement('section');
  root.style.cssText = 'width: 640px; height: 360px; display: flex';
  document.body.append(root);
  const kernel = fakeKernel(TERMINAL_TOPICS);
  const view = new TerminalView({ kernel: kernel.client, root, mac: false });
  kernel.client.start();
  kernel.socket().open();
  kernel.socket().reply({ sequence: 1, reload: false, run: 'a' });
  await settle();
  const notice = () => (root.querySelector('.terminal-notice').hidden
    ? null : root.querySelector('.terminal-notice').textContent);
  const sent = (method) => kernel.socket().sent.filter((request) => request.method === method);
  const output = (name, text, more = {}) => kernel.socket().notify('kernel.terminals.output',
    { place: 'local', name, data: toBase64(typedText(text)), ...more });
  const session = (name) => ({ id: name, place: 'local', terminal: name, state: 'idle' });
  return { kernel, view, root, notice, sent, output, session };
}

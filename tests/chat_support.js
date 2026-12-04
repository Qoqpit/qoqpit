// For the chat's unit tests: the real ChatView on a fake kernel whose answers the test
// gives by hand, and events of a conversation to give it.

import { ChatView } from '/chat.js';
import { fakeKernel, settle } from '/support.js';

export function event(id, fields = {}) {
  return {
    id,
    kind: 'message',
    at: fields.at ?? '2026-12-04T10:00:00Z',
    sender: { kind: 'agent', session: null },
    text: id,
    reply: null,
    tool: null,
    call: null,
    result: null,
    error: false,
    waiting: false,
    uncertain: false,
    ...fields,
  };
}

export const EMPTY = { events: [], more: false, waiting: [] };

export function session(id, fields = {}) {
  return { id, name: `Session ${id}`, state: 'idle', waitingFor: null, reason: null, ...fields };
}

// The chat in a root of its own, connected, with the requests it made and a way to
// answer or refuse each by its method.
export async function fakeChat({ full = false } = {}) {
  const kernel = fakeKernel(['kernel.sessions.chat.changed']);
  const stored = new Map();
  const refuse = () => {
    throw new DOMException('The quota has been exceeded.', 'QuotaExceededError');
  };
  const storage = {
    getItem: (key) => stored.get(key) ?? null,
    setItem: full ? refuse : (key, value) => stored.set(key, value),
  };
  const root = document.createElement('section');
  root.id = 'chat';
  root.style.height = '400px';
  root.style.display = 'flex';
  document.body.replaceChildren(root);
  const chat = new ChatView({ kernel: kernel.client, root, storage, nameOf: (id) => (id === 'b' ? 'Session b' : null) });
  kernel.client.start();
  kernel.socket().open();
  kernel.socket().reply({ sequence: 1, reload: false, run: 'r' });
  await settle();
  const requests = () => kernel.socket().sent.slice(1);
  const pending = (method) => requests().filter((request) => request.method === method);
  const reply = async (request, result) => {
    kernel.socket().reply(result, request.id);
    await settle();
  };
  const fail = async (request, message, reason) => {
    kernel.socket().fail({ code: -32004, message, data: { reason } }, request.id);
    await settle();
  };
  const box = () => root.querySelector('.chat-text');
  const type = (text) => {
    box().value = text;
    box().dispatchEvent(new Event('input'));
  };
  const press = (code, fields = {}) => box().dispatchEvent(new KeyboardEvent('keydown', { code, key: code, ...fields }));
  let sequence = 1;
  const change = async (payload) => {
    sequence += 1;
    kernel.socket().event('kernel.sessions.chat.changed', sequence, payload);
    await settle();
  };
  const shown = () => [...root.querySelectorAll('.chat-items > *, .chat-queue > *')].map(
    (node) => `${node.className}:${node.querySelector('.msg-body, .fold-line')?.textContent ?? node.textContent}`.trim(),
  );
  return { kernel, chat, stored, root, pending, reply, fail, box, type, press, change, shown };
}

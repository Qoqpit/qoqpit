// The elements shared by the chat's tools, notices and controls.

import { icon } from './icons.js';

export function toolDetail(event) {
  const parts = [element('pre', 'tool-input', event.text)];
  if (event.result !== null && event.result !== undefined) {
    parts.push(element('pre', `tool-result${event.error ? ' failed' : ''}`, event.result));
  }
  return parts;
}

// A line opened on demand; what it holds is drawn when it is first opened, and stays
// open while the conversation changes around it, as `open` keeps its key.
export function foldable(open, className, key, content) {
  const root = element('details', className);
  const summary = element('summary', 'fold-line');
  const inside = element('div', 'fold-content');
  root.append(summary, inside);
  const fill = () => inside.childElementCount === 0 && inside.append(...content());
  root.addEventListener('toggle', () => {
    if (root.open) {
      open.add(key);
      fill();
    } else {
      open.delete(key);
    }
  });
  if (open.has(key)) {
    root.open = true;
    fill();
  }
  return { root, summary, dataset: root.dataset };
}

export function messageResult(event) {
  return event.result == null ? [] : [element('p', `msg-result${event.error ? ' failed' : ''}`, event.result)];
}

export function clock(at) {
  return new Date(at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}

export function element(tag, className, text) {
  const node = document.createElement(tag);
  node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

export function iconButton(name, label, onClick) {
  const button = element('button', 'icon');
  button.type = 'button';
  button.title = label;
  button.setAttribute('aria-label', label);
  button.append(icon(name));
  button.addEventListener('click', onClick);
  return button;
}

function showAction(parent, button, visible) {
  if (visible && button.parentNode === null) parent.append(button);
  if (!visible) button.remove();
}

export function chatCompose(onDraft, onKey, onSend) {
  const compose = element('form', 'chat-compose');
  const box = element('textarea', 'chat-text');
  box.rows = 1;
  box.setAttribute('aria-label', 'Message');
  box.addEventListener('input', () => onDraft(box.value));
  box.addEventListener('keydown', onKey);
  const send = iconButton('send', 'Send', () => {});
  send.type = 'submit';
  send.classList.add('chat-send');
  compose.append(box, send);
  compose.addEventListener('submit', (event) => {
    event.preventDefault();
    onSend();
  });
  return { compose, box, send };
}

export function sendAlert(onRetry, onDismiss) {
  const root = element('p', 'chat-unsent');
  const text = element('span', 'chat-unsent-text');
  text.setAttribute('role', 'alert');
  const retry = element('button', 'chat-retry', 'Retry send');
  const dismiss = element('button', 'chat-retry', 'Dismiss retry');
  retry.type = dismiss.type = 'button';
  retry.addEventListener('click', onRetry);
  dismiss.addEventListener('click', onDismiss);
  root.append(text);
  const show = (message, canRetry, canDismiss) => {
    root.hidden = message === null;
    text.textContent = message ?? '';
    showAction(root, retry, canRetry);
    showAction(root, dismiss, canDismiss);
  };
  return { root, show };
}

export function stopButton(onClick) {
  const button = element('button', 'chat-stop', 'Stop');
  button.type = 'button';
  button.prepend(icon('stop'));
  button.addEventListener('click', onClick);
  return button;
}

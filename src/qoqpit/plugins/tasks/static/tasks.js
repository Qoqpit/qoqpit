import { connect } from '/screen-client.js';

const qoqpit = await connect();
const tasks = document.getElementById('tasks');
const empty = document.getElementById('empty');
const errors = document.getElementById('errors');
const actionError = document.getElementById('action-error');
const refresh = document.getElementById('refresh');
const dialog = document.getElementById('start');
const form = dialog.querySelector('form');
const submit = document.getElementById('submit');
const cancel = document.getElementById('cancel');
const issueTitle = document.getElementById('issue-title');
const startError = document.getElementById('start-error');
const labels = {
  notStarted: 'Not started',
  waiting: 'Waiting',
  working: 'Working',
  finished: 'Finished',
};
let defaults;
let chosen;
let readVersion = 0;
let drawn;

function node(tag, name, text) {
  const element = document.createElement(tag);
  if (name) element.className = name;
  if (text) element.textContent = text;
  return element;
}

function report(element, error) {
  element.textContent = error?.reason || error?.message || '';
  element.hidden = !element.textContent;
}

function ref(task) {
  return { repository: task.repository, number: task.number };
}

function action(title, work) {
  const button = node('button', null, title);
  button.type = 'button';
  button.addEventListener('click', async () => {
    report(actionError, null);
    button.disabled = true;
    try {
      await work();
    } catch (error) {
      report(actionError, error);
    } finally {
      button.disabled = false;
    }
  });
  return button;
}

function row(task) {
  const item = node('li', 'task');
  const details = node('div', 'details');
  const controls = node('div', 'actions');
  details.append(
    node('p', 'reference', `${task.repository} #${task.number}`),
    node('p', 'title', task.title),
  );
  if (task.reason) details.append(node('p', 'reason', task.reason));
  controls.append(node('span', 'state', labels[task.state]));
  if (task.canStart) controls.append(action('Start', () => openStart(task)));
  if (task.canRemove) {
    controls.append(action('Remove', async () => {
      await qoqpit.call('tasks.remove', ref(task));
      await draw();
    }));
  }
  if (task.session) {
    controls.append(action('Open chat', () => qoqpit.selectSession(task.session)));
  }
  item.append(details, controls);
  return item;
}

async function draw(fresh = false) {
  const version = ++readVersion;
  try {
    const list = await qoqpit.call('tasks.list', { refresh: fresh });
    if (version !== readVersion) return;
    defaults = list.defaults;
    const signature = JSON.stringify(list.tasks);
    if (signature !== drawn) {
      tasks.replaceChildren(...list.tasks.map(row));
      drawn = signature;
    }
    errors.replaceChildren(...Object.entries(list.errors).map(([source, reason]) =>
      node('li', null, `${source} — ${reason}`)));
    empty.hidden = list.tasks.length > 0;
    if (list.loading) empty.textContent = 'Loading tasks…';
    else if (!Object.keys(defaults.folders).length) {
      empty.textContent = 'Add GitHub repositories in Settings to see tasks here.';
    } else {
      empty.textContent = Object.keys(list.errors).length ? '' : 'No assigned open issues.';
    }
  } catch (error) {
    if (version === readVersion) report(actionError, error);
  }
}

function options(select, choices, preferred) {
  select.replaceChildren(...choices.map((choice) => new Option(choice.name, choice.id)));
  if (choices.some(({ id }) => id === preferred)) select.value = preferred;
}

async function openStart(task) {
  const [{ agentKinds }, { places }] = await Promise.all([
    qoqpit.call('kernel.agentKinds.list'),
    qoqpit.call('kernel.terminals.list'),
  ]);
  if (dialog.open) return;
  chosen = task;
  issueTitle.textContent = task.title;
  options(form.elements.kind, agentKinds.filter((kind) => kind.state === 'ready'), defaults.kind);
  options(form.elements.place, places, defaults.place);
  form.elements.folder.value = defaults.folders[task.repository] ?? '';
  report(startError, null);
  dialog.showModal();
}

cancel.addEventListener('click', () => dialog.close());
dialog.addEventListener('cancel', (event) => {
  if (submit.disabled) event.preventDefault();
});
async function startTask() {
  if (submit.disabled || !form.reportValidity()) return;
  const values = Object.fromEntries(new FormData(form));
  submit.disabled = true;
  cancel.disabled = true;
  report(startError, null);
  try {
    await qoqpit.call('tasks.start', { ...ref(chosen), ...values });
    dialog.close();
    await draw();
  } catch (error) {
    report(startError, error);
  } finally {
    submit.disabled = false;
    cancel.disabled = false;
  }
}
submit.addEventListener('click', startTask);
form.elements.folder.addEventListener('keydown', (event) => {
  if (event.isComposing || !['Enter', 'NumpadEnter'].includes(event.code)) return;
  event.preventDefault();
  void startTask();
});
refresh.addEventListener('click', async () => {
  report(actionError, null);
  refresh.disabled = true;
  try {
    await draw(true);
  } finally {
    refresh.disabled = false;
  }
});

await qoqpit.on('tasks.changed', () => draw());
qoqpit.onReady(() => draw());
await draw();

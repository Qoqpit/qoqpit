// The main area: the bar naming the chosen session and the room for its chat. The chat
// itself comes later (Task 16); until then the room names the session.

export function heading(session) {
  return session === null ? 'Choose a session' : session.name;
}

export function placeholder(session) {
  return session === null
    ? 'Choose a session on the left, or start a new one with +.'
    : `The chat of ${session.name} will be shown here.`;
}

export class MainArea {
  constructor(root) {
    this.title = root.querySelector('#title');
    this.chat = root.querySelector('#chat');
  }

  show(session) {
    this.title.textContent = heading(session);
    const note = document.createElement('p');
    note.className = 'placeholder';
    note.textContent = placeholder(session);
    this.chat.replaceChildren(note);
    this.chat.dataset.session = session?.id ?? '';
  }
}

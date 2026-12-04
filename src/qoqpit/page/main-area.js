// The main area: the bar naming the chosen session, and its chat (chat.js).

export function heading(session) {
  return session === null ? 'Choose a session' : session.name;
}

export class MainArea {
  constructor(root, { chat }) {
    this.title = root.querySelector('#title');
    this.chat = chat;
  }

  show(session) {
    this.title.textContent = heading(session);
    this.chat.show(session);
  }
}

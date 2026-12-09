// The session menu's switch for a harness that approves its agent's requests by itself: its
// plugin declares the settings `approve`, on while it does, and `approveLeft`, the ids of the
// sessions whose requests it leaves to the person. The switch is offered for a session of that
// harness while `approve` is on, checked while its requests are approved; switched off, they
// wait for the person. The list keeps the newest sessions switched off.

import { showToast } from './toast.js';

const KEPT = 500;

export function leftSessions(value) {
  try {
    const left = JSON.parse(value ?? '[]');
    return Array.isArray(left) ? left.filter((id) => typeof id === 'string') : [];
  } catch {
    return [];
  }
}

export function switched(left, id) {
  return left.includes(id) ? left.filter((each) => each !== id) : [...left, id].slice(-KEPT);
}

export class SessionApprovals {
  // `harnesses()` gives the kernel's harnesses, each with its plugin.
  constructor({ store, harnesses }) {
    Object.assign(this, { store, harnesses });
  }

  keys(session) {
    const plugin = (this.harnesses() ?? []).find((harness) => harness.id === session.harness)?.plugin;
    if (!plugin || !this.store.get(`${plugin}.approveLeft`)) return null;
    return { approve: `${plugin}.approve`, left: `${plugin}.approveLeft` };
  }

  items(session) {
    const keys = this.keys(session);
    if (keys === null || this.store.get(keys.approve)?.value !== true) return [];
    const on = !leftSessions(this.store.get(keys.left)?.value).includes(session.id);
    const description = on ? null : 'Its requests wait for you';
    return [{ label: 'Approve requests by itself', icon: 'bolt', description, current: on, action: () => this.switch(keys.left, session.id) }];
  }

  async switch(key, id) {
    try {
      const left = leftSessions(this.store.get(key)?.value);
      this.store.put(await this.store.write(key, JSON.stringify(switched(left, id))));
    } catch {
      showToast('Could not change how this session\'s requests are approved.');
    }
  }
}

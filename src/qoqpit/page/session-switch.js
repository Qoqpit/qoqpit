// Switching a session's agent (`kernel.sessions.switch`): the session's mark before its name in
// the head, a button there (its harness's name, then "Switch agent"), and Switch agent in the head's menu after Rename, open the agents of
// `kernel.sessions.switchChoices`,
// the current one with its check and model, each other one with the model it starts with or,
// greyed, why it cannot start here; an agent that works or waits is switched only after the
// person confirms that its work ends. The new agent's line in the chat ("… took over from …")
// is the kernel's notice (`noticeLine` of chat-elements.js), and a switch that failed is said
// in the chat's card of the interrupted session (chat-activity.js) with Resume and the earlier
// agent's name (session-resume.js). The functions above `AgentSwitch` hold its logic and know
// nothing of the page.

import { Menu } from './menu.js';
import { modelName } from './model-name.js';
import { harnessDrawing, markLetters, markWords, sessionMark } from './session-mark.js';
import { showToast } from './toast.js';

export const SWITCHED_PREFIX = 'notice-switched-';
export const MENU_HEADING = 'Agent for this conversation';
export const MENU_FOOT = 'The new agent reads the conversation so far. The name stays the same.';
const BUSY = new Set(['ending', 'starting']);
const AT_WORK = new Set(['working', 'waiting']);

function capital(text) {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

// What the head's Switch agent offers for `session`: null for none (a plain terminal, an ended
// session), else whether it is busy switching and why it is off.
export function switchOf(session) {
  if (!session || session.plain || session.state === 'ended') return null;
  if (BUSY.has(session.switch?.state)) return { busy: true, off: 'Switching agent…' };
  if (session.state === 'sleeping' || session.sleep) return { busy: false, off: 'Wake the session to switch its agent' };
  if (session.state === 'starting') return { busy: false, off: 'The session is starting' };
  if (session.state === 'unknown') return { busy: false, off: 'It is not known whether its agent still runs' };
  return { busy: false, off: null };
}

// The line under an agent in the menu: the current one's model, what another does, or why it
// cannot be chosen.
export function choiceLine(choice) {
  const model = modelName(choice.model);
  if (choice.current) return model ? `Current agent · ${model}` : 'Current agent';
  if (choice.reason) return capital(choice.reason);
  return model ? `Continues this conversation · ${model}` : 'Continues this conversation';
}

// Whether switching ends work under way, which the person confirms first.
export function needsConfirmation(session) {
  return AT_WORK.has(session.state);
}

// The confirmation's words: who is switched to, and what happens to the work under way.
export function confirmation(current, chosen, session) {
  const doing = session.state === 'waiting' ? 'is waiting for you' : 'is still working';
  return {
    title: `Switch to ${chosen}?`,
    lead: `${current} ${doing}. Switching ends its current work; ${chosen} goes on from the conversation so far.`,
  };
}

// What the chat says of a switch that failed, with the earlier agent left: its lead, the rest,
// the name Resume carries and when it was asked; null otherwise.
export function switchFailure(session) {
  const failed = session?.switch;
  if (failed?.state !== 'failed' || !['interrupted', 'unknown'].includes(session.state)) return null;
  const why = failed.reason ? `${capital(failed.reason).replace(/\.$/, '')}. ` : '';
  return {
    lead: `Could not start ${failed.name}.`,
    rest: `${why}${failed.previousName} stopped; you can resume it with the same conversation.`,
    resume: `Resume ${failed.previousName}`,
    at: failed.asked,
  };
}

// A harness's mark for a menu row: the drawing its plugin gives, else the letters of its name.
export function harnessMark(name, drawing) {
  const mark = document.createElement('span');
  mark.className = 'switch-mark';
  mark.setAttribute('aria-hidden', 'true');
  if (drawing) {
    mark.append(harnessDrawing(drawing));
  } else {
    mark.classList.add('letters');
    mark.textContent = markLetters(name);
  }
  return mark;
}

export class AgentSwitch {
  // `names` gives the sidebar's names, with the harnesses' marks; `describe` words an error.
  constructor({ kernel, root, names = () => null, describe = (error) => (error.reason ? capital(error.reason) : error.message) }) {
    Object.assign(this, { kernel, names, describe });
    this.button = root.querySelector('#session-switch');
    this.button.addEventListener('click', () => this.session && this.open(this.session, this.button));
    this.dialog = root.querySelector('#switch-dialog');
    this.dialog.querySelector('.cancel').addEventListener('click', () => this.dialog.close('cancel'));
    this.menu = new Menu(document.body);
    this.pending = new Set();
    this.session = null;
    this.mark = null;
  }

  // The head's Switch agent for the session shown, or none: its mark (session-mark.js), drawn
  // again when one is given, named by the mark's words.
  draw(session, mark = this.mark) {
    this.session = session;
    const offer = switchOf(session);
    this.button.hidden = offer === null || mark === null;
    if (this.button.hidden) return;
    if (mark !== this.mark) {
      const drawn = sessionMark(mark);
      drawn.removeAttribute('title');
      this.button.replaceChildren(drawn);
    }
    this.mark = mark;
    const words = markWords(mark);
    const busy = offer.busy || this.pending.has(session.id);
    const off = busy ? 'Switching agent…' : offer.off;
    this.button.classList.toggle('busy', busy);
    this.button.setAttribute('aria-label', `${words.join(', ')}. Switch agent`);
    this.button.title = `${words.join(' · ')}\n${off ?? 'Switch agent: go on with another agent in a new conversation'}`;
    if (off === null) this.button.removeAttribute('aria-disabled');
    else this.button.setAttribute('aria-disabled', 'true');
  }

  // The head menu's row, after Rename.
  menuItem(session, anchor) {
    const offer = switchOf(session);
    if (offer === null || offer.off !== null || this.pending.has(session.id)) return null;
    return { label: 'Switch agent…', icon: 'switch', action: () => this.open(session, anchor) };
  }

  // Open the agents to choose from under `anchor`.
  async open(session, anchor) {
    if (switchOf(session)?.off !== null || this.pending.has(session.id)) return;
    let answer;
    try {
      answer = await this.kernel.call('kernel.sessions.switchChoices', { id: session.id });
    } catch (error) {
      showToast(this.describe(error), { icon: 'warning' });
      return;
    }
    if (answer.reason) {
      showToast(answer.reason, { icon: 'warning' });
      return;
    }
    const current = answer.choices.find((choice) => choice.current);
    const marks = this.names()?.marks ?? new Map();
    const rows = answer.choices.map((choice) => ({
      label: choice.name,
      mark: harnessMark(choice.name, marks.get(choice.harness) ?? null),
      description: choiceLine(choice),
      current: choice.current,
      disabled: Boolean(choice.reason),
      action: () => choice.current || this.choose(session, current?.name ?? session.harness, choice),
    }));
    this.menu.show({ anchor, label: `${MENU_HEADING}: ${session.name}`, items: [{ heading: MENU_HEADING }, ...rows, { text: MENU_FOOT }], end: true });
  }

  // Switch to `choice`, once the person confirmed it when work is under way.
  async choose(session, current, choice) {
    const latest = this.session?.id === session.id ? this.session : session;
    const stopWork = needsConfirmation(latest);
    if (stopWork && !(await this.confirm(confirmation(current, choice.name, latest)))) return;
    this.pending.add(session.id);
    this.draw(this.session);
    try {
      await this.kernel.call('kernel.sessions.switch', { id: session.id, harness: choice.harness, stopWork });
    } catch (error) {
      showToast(this.describe(error), { icon: 'warning' });
    } finally {
      this.pending.delete(session.id);
      this.draw(this.session);
    }
  }

  confirm(words) {
    this.dialog.querySelector('h2').textContent = words.title;
    this.dialog.querySelector('.lead').textContent = words.lead;
    this.dialog.returnValue = '';
    return new Promise((resolve) => {
      this.dialog.addEventListener('close', () => resolve(this.dialog.returnValue === 'switch'), { once: true });
      this.dialog.showModal();
    });
  }
}

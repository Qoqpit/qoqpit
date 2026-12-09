// The moves the agent of a session makes on this page (pages.py). The page tells the kernel
// which session it shows and which it follows: the session whose agent moved it last, until
// the person moves the page by a click or a key. Those are the sessions it belongs to; their
// agents' moves come to it as events of kernel.pages.moves, and the page answers each,
// taken with what it did or refused with why, so that the agent is never told a page did
// what none did. The parts of the page say what they carry out with `handle(op, run)`: `run`
// gets the move and resolves to what it did, or throws why it does not take it.

export const MOVE_TOPICS = ['kernel.pages.moves'];
// The input events by which the person moves the page; a move arrives in a message of the
// WebSocket, never as one of these.
const PERSON = ['click', 'keydown', 'pointerdown', 'pointerup', 'mousedown', 'touchend', 'submit'];

// Why a page does not take a move, said to the agent as it is.
export class Refusal extends Error {}

export class PageMoves {
  constructor({ kernel }) {
    this.kernel = kernel;
    this.handlers = new Map();
    this.session = null;
    this.follows = null;
    this.reported = null;
    kernel.on('kernel.pages.moves', (move) => this.offered(move));
    kernel.onReady(() => {
      this.reported = null;
      this.report();
    });
  }

  handle(op, run) {
    this.handlers.set(op, run);
  }

  // Whether a move of the agent of `session` may move this page.
  belongs(session) {
    return session !== null && (session === this.session || session === this.follows);
  }

  // The page shows the session `id`, or none. Moved there by the person's click or key, it
  // follows no agent any more.
  showing(id) {
    if (id === this.session) return;
    this.session = id;
    this.personMoved();
    this.report();
  }

  // The person moved the page, if the event being handled is their click or key, or with
  // `force` where only they can have; the page then follows no agent.
  personMoved(force = false) {
    const event = window.event;
    if (!force && !(event?.isTrusted && PERSON.includes(event.type))) return;
    if (this.follows === null) return;
    this.follows = null;
    this.report();
  }

  report() {
    const shows = { session: this.session, follows: this.follows };
    const said = JSON.stringify(shows);
    if (said === this.reported || this.kernel.status !== 'connected') return;
    this.reported = said;
    this.kernel.call('kernel.pages.show', shows).catch(() => {
      this.reported = null; // The connection dropped; the next one says it again.
    });
  }

  async offered(move) {
    const run = this.handlers.get(move.op);
    let taken = false;
    let said;
    try {
      if (run === undefined) throw new Refusal('This page cannot do that');
      if (!this.belongs(move.session)) throw new Refusal('This page no longer shows this session');
      said = await run(move);
      taken = true;
      this.follows = move.session;
      this.report();
    } catch (error) {
      said = error instanceof Refusal ? error.message : `The page failed: ${error.message ?? error}`;
    }
    this.kernel.call('kernel.pages.answer', { move: move.id, taken, said: String(said ?? '').slice(0, 300) }).catch(() => {});
  }
}

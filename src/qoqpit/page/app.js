// The page: the API client, the sidebar with its places, the main area with its chat,
// terminal and note views and the Files panel, the voice, the plugins' screens, the
// settings with their Set-up checklist and this device's notifications, put together.

import { KernelClient, Submissions, apiAddress, deviceId, pageStorage } from './api.js';
import { followAppearance } from './appearance.js';
import { ChatView } from './chat.js';
import { CHAT_TOPICS } from './chat-model.js';
import { ChatCopy } from './chat-copy.js';
import { ChatSelection, copyAction } from './chat-selection.js';
import { commentAction } from './quotes.js';
import { quoteBlock } from './quote-draft.js';
import { selectionActions } from './selection-actions.js';
import { CommandList } from './command-list.js';
import { SelectionReading } from './selection-reading.js';
import { SelectionTalk } from './selection-talk.js';
import { ContextRing } from './context-ring.js';
import { COPY_TOPICS, CopySettings } from './copy-settings.js';
import { addCloseButtons } from './dialogs.js';
import { FilesPanel } from './files.js';
import { pathIn } from './files-model.js';
import { FocusMode } from './focus-mode.js';
import { ForkForm } from './fork.js';
import { SessionApprovals } from './session-approvals.js';
import { HeadMenu } from './head-menu.js';
import { ListTabs } from './list-tabs.js';
import { MainArea } from './main-area.js';
import { MessageHistory } from './message-history.js';
import { CHANGE_TOPICS } from './session-changes.js';
import { NewSessionForm } from './new-session-form.js';
import { Sleeps } from './session-sleep.js';
import { AgentSwitch } from './session-switch.js';
import { workspaceTrustFor } from './session-preparation.js';
import { NOTE_TOPICS } from './note-model.js';
import { NoteList } from './note-list.js';
import { Notices } from './notices.js';
import { NewNote } from './note-new.js';
import { talkNotes } from './note-reading.js';
import { GROUP_TOPICS } from './note-list-model.js';
import { SessionGroups } from './session-groups.js';
import { SessionProperties } from './session-properties.js';
import { SESSION_GROUP_TOPICS } from './session-groups-model.js';
import { NotesView } from './notes.js';
import { NotePoint } from './note-point.js';
import { MOVE_TOPICS, PageMoves } from './page-moves.js';
import { PageCommands } from './page-commands.js';
import { PlacesPage } from './places-page.js';
import { PluginList } from './plugin-list.js';
import { PLACE_TOPICS, Places } from './places.js';
import { DEFAULT_SESSIONS, DefaultSessions } from './session-defaults.js';
import { LIMITS, ScreenHost, refusalError } from './screen-host.js';
import { SCREEN_TOPICS, Screens } from './screens.js';
import { ScreenKeyboard } from './screen-keyboard.js';
import { SETTINGS_TOPICS, SettingStore } from './settings-store.js';
import { SIDE_CHAT_TOPICS, SideChatPanel } from './side-chat.js';
import { offerSideChat } from './side-chat-selection.js';
import { SetupPage, voiceProblems } from './setup-page.js';
import { SettingsWindow } from './settings-window.js';
import { Shortcuts, shortcutPage } from './shortcuts.js';
import { Sidebar, TOPICS, errorText } from './sidebar.js';
import { SidebarFrame } from './sidebar-frame.js';
import { STATUS_TOPICS, SidebarStatus } from './sidebar-status.js';
import { TERMINAL_TOPICS } from './terminal.js';
import { TerminalFiles } from './terminal-files.js';
import { TerminalTabs } from './terminal-tabs.js';
import { COPY_SETTING } from './terminal-mouse.js';
import { showToast } from './toast.js';
import { BrowserListener, BrowserSpeaker, BrowserTones } from './voice.js';
import { EngineListener, EngineSpeaker, VoiceEngines } from './voice-engines.js';
import { PluginEngines } from './voice-plugin-engines.js';
import { carryVoices } from './voice-picks.js';
import { VoiceSettings } from './voice-settings.js';
import { VoiceView } from './voice-view.js';

const storage = pageStorage();
const device = deviceId(storage);
const kernel = new KernelClient({
  url: apiAddress(location),
  topics: [...TOPICS, ...CHAT_TOPICS, ...SETTINGS_TOPICS, ...TERMINAL_TOPICS, ...SCREEN_TOPICS, ...NOTE_TOPICS, ...GROUP_TOPICS, ...SESSION_GROUP_TOPICS, ...COPY_TOPICS, ...CHANGE_TOPICS, ...STATUS_TOPICS, ...PLACE_TOPICS, ...SIDE_CHAT_TOPICS, ...MOVE_TOPICS],
  device,
});
const submissions = new Submissions(kernel, pageStorage(() => window.sessionStorage));
const store = new SettingStore({ kernel, device });
followAppearance(store, storage);
carryVoices(store);
const settings = new SettingsWindow({ store, root: document.body, opener: document.getElementById('open-settings') });
const engines = new VoiceEngines({ store, storage, notify: (text) => showToast(text) });
new PluginEngines({ kernel, engines }).start();
const listener = new EngineListener({ engines, browser: new BrowserListener() });
const speaker = new EngineSpeaker({ engines, browser: new BrowserSpeaker() });
// The note the kernel gives after a message said aloud (`kernel.answerLengths.list`).
let spoken = '';
kernel.onReady(() => kernel.call('kernel.answerLengths.list').then((lengths) => { spoken = lengths.spoken; }, () => {}));
const voice = new VoiceView({
  store,
  listener,
  speaker,
  storage,
  tones: new BrowserTones(),
  spoken: () => spoken,
  send: (id, text, instruction) => chat.say(id, text, instruction),
  stop: (id) => chat.session?.id === id && chat.stopTurn(),
});
const voiceSettings = new VoiceSettings({ store, window: settings, listener, speaker, reader: voice.reader, engines });
new DefaultSessions({ kernel, settings, sessions: () => sidebar.list.sessions.values() }).addPages();
settings.addPage(new PlacesPage({ kernel, settings }).page());
settings.addPage(voiceSettings.page());
// A tap on a notification shows its session, alone on a telephone.
const notices = new Notices({
  storage,
  settings,
  open: (id) => {
    if (sidebar.list.get(id) === null) return;
    if (settings.dialog.open) settings.dialog.close();
    sidebar.choose(id);
    if (frame.over) frame.toggle();
  },
});
settings.addPage(notices.page());
settings.addPage(shortcutPage());
settings.addPage(new CopySettings({ kernel, settings }).page());
settings.addPage(new PluginList({ kernel, settings }).page());
const setup = new SetupPage({ kernel, settings, voice: () => voiceSettings.options().on, listener, speaker });
settings.addPage(setup.page());
const chat = new ChatView({
  kernel,
  submissions,
  root: document.getElementById('chat'),
  storage,
  nameOf: (id) => sidebar.list.get(id)?.name ?? null,
  voice,
  settings: store,
  openFile: (path) => {
    const inside = pathIn(path, files.root);
    if (inside !== null) files.open(inside);
  },
});
const canComment = (passage, session) => session !== null && passage.session === session.id && !chat.box.disabled;
const sideChat = new SideChatPanel({
  kernel,
  submissions,
  root: document.body,
  storage,
  nameOf: (id) => sidebar.list.get(id)?.name ?? null,
  settings: store,
  capabilitiesOf: (session) => sidebar.harnesses?.find((harness) => harness.id === session.harness)?.capabilities ?? {},
});
selectionActions.register('comment', commentAction({ canComment }));
offerSideChat(selectionActions, sideChat, quoteBlock);
selectionActions.register('talk-about', new SelectionTalk({ chat, voice }).action());
selectionActions.register('read-aloud', new SelectionReading({ chat, voice }).action());
selectionActions.register('copy', copyAction());
const selection = new ChatSelection({ chat });
speaker.onVoices(() => {
  selection.refresh();
  notes.selection.refresh();
});
new ChatCopy({ chat });
new ScreenKeyboard();
const terminal = new TerminalTabs({
  kernel,
  root: document.getElementById('terminal'),
  storage,
  entries: () => [...sidebar.list.sessions.values()],
  places: () => sidebar.places,
  copyOnDrag: () => store.get(COPY_SETTING)?.value !== false,
  plain: { opened: (info) => sidebar.plain.opened(info, true), say: (text) => sidebar.plain.say(text), askToEnd: (entry, why) => sidebar.plain.askToEnd(entry, why) },
});
new TerminalFiles({ kernel, tabs: terminal });
const sleeps = new Sleeps({ kernel, describe: errorText });
sleeps.attachChat(chat);
sleeps.watchDrafts(chat.drafts, device, chat.quotes);
const switcher = new AgentSwitch({ kernel, root: document.body, names: () => sidebar.names });
const main = new MainArea({ kernel, root: document.body, storage, chat, terminal, sleeps, switcher });
const properties = new SessionProperties({ root: document.body, names: () => sidebar.names, group: (id) => groups.groupOfSession(id) });
const files = new FilesPanel({ kernel, root: document.body, storage, properties });
const ring = new ContextRing({ kernel, root: document.body });
const sessions = { get: (id) => sidebar.list.get(id), all: () => sidebar.list.ordered().filter((each) => !each.plain), names: () => sidebar.names };
new CommandList({ kernel, chat, sessions: sessions.all, names: sessions.names });
const notes = new NotesView({ kernel, main, root: document.body, storage, sessions, voice, newNote: () => newNote.show() });
voice.useNotes(talkNotes(notes));
const newNote = new NewNote({ kernel, root: document.body, notes, opener: document.getElementById('session-menu') });
// The moves agents make on the pages of their own sessions, such as showing a note.
const moves = new PageMoves({ kernel });
new NotePoint({ notes, moves, sessions, reader: voice.reader, show: (id) => sidebar.choose(id) });

// What a screen may ask of the page. A message names the screen it comes from, so that no
// screen speaks as the page.
const host = new ScreenHost({
  kernel,
  requests: {
    selectSession: ({ id }) => {
      if (sidebar.list.get(id) === null) throw refusalError('No such session');
      sidebar.choose(id);
    },
    openNote: ({ id }) => {
      const note = notes.notes.get(id);
      if (note === undefined) throw refusalError('No such note');
      const holder = note.holders.includes(sidebar.choice) ? sidebar.choice : note.holders.find((each) => sidebar.list.get(each) !== null);
      if (holder === undefined) throw refusalError('No session holds the note');
      sidebar.choose(holder);
      notes.open(id);
    },
    showMessage: ({ text }, screen) => showToast(`${screen.title}: ${text}`),
  },
});
const screens = new Screens({ kernel, host, main, root: document.body, storage, changed: () => list.draw() });
main.onChange(() => ring.cover(main.tab !== null));
const openBeside = (holder, id) => { sidebar.choose(holder); notes.open(id); };
const alone = () => newNote.show({ alone: true, opened: (note) => list.open(note.id) });
const list = new NoteList({ kernel, root: document.body, storage, notes, sessions, main, openBeside, closeScreens: () => screens.open(null), newNote: alone });
let places = null; // The places, made once the sidebar is.
const sidebar = new Sidebar({
  kernel,
  submissions,
  root: document.body,
  storage,
  sleeps,
  settings: store,
  openSettings: () => settings.open(DEFAULT_SESSIONS),
  onChoose: (chosen) => {
    // A plain terminal is shown alone, with none of a session's agent, notes or screens.
    const session = chosen?.plain ? null : chosen;
    if ((session?.id ?? null) !== (chat.session?.id ?? null)) selection.hide();
    main.show(chosen, sidebar.harnesses ?? [], sidebar.names);
    sidebar.plain.show(chosen, sidebar.places);
    sidebar.resumes.showChat(session);
    sleeps.showChat(session);
    sideChat.show(session);
    ring.show(session, sidebar.harnesses ?? []);
    notes.show(session);
    files.show(session);
    host.setSession(session);
    list.draw();
    places?.draw();
    moves.showing(chosen?.id ?? null);
    notices.observe([...sidebar.list.sessions.values()]);
  },
  onPick: () => { screens.open(null); list.leave(); places?.page.close(); },
  onStarted: () => chat.box.focus(),
});
const creating = sidebar.createDialog;
places = new Places({
  kernel,
  root: document.body,
  sidebar,
  main,
  closeScreens: () => { screens.open(null); list.page.close(); },
  newSession: (place) => sidebar.openCreating(creating, creating.querySelector('form'), place),
  storage,
});
sidebar.plain.besideOpened = (info) => {
  terminal.select(info.beside, info.id);
  main.showTerminal(info.beside);
};
// What an agent's page command moves here; the person's own choice of a view ends a follow.
new PageCommands({ kernel, moves, sidebar, main, settings, store, speaker, voiceOptions: () => voiceSettings.options() });
main.onChoose(() => moves.personMoved());
const groups = new SessionGroups({ kernel, root: document.body, sidebar, files, properties });
const more = document.getElementById('session-menu');
const fork = new ForkForm({
  kernel,
  root: document.body,
  harnesses: () => sideChat.harnesses,
  names: (session) => ({
    harness: sidebar.harnesses?.find((harness) => harness.id === session.harness)?.name ?? session.harness,
    kind: session.kind ? sidebar.names.kinds.get(session.kind)?.name ?? session.kind : null,
  }),
  trusts: (session) => workspaceTrustFor(sidebar.harnesses, session.harness),
  choose: (id) => sidebar.choose(id),
});
chat.composer.offers = (session) => [...fork.offers(session), ...sideChat.offers(session)];
const approvals = new SessionApprovals({ store, harnesses: () => sidebar.harnesses });
new HeadMenu({ root: document.body, main, plain: sidebar.plain, newNote, notes, actions: (session, rename) => groups.sessionItems(session, rename, more), sideChat, fork, approvals });
new NewSessionForm({ kernel, root: document.body });
addCloseButtons(document.body);
sidebar.resumes.attachChat(chat.status);
new MessageHistory(chat);
const frame = new SidebarFrame({ root: document.body, storage });
new ListTabs({ root: document.body });
// A telephone shows one thing at a time: the list of sessions while nothing else is shown.
const showNothing = () => {
  frame.setEmpty(main.session === null && main.tab === null);
  notices.showing(main.tab === null ? main.session?.id ?? null : null);
};
main.onChange(showNothing);
showNothing();
const focus = new FocusMode({ root: document.body, main, box: chat.box });
new Shortcuts({ root: document.body, sidebar, frame, main, chat, files, voice, settings, focus });
const local = () => voiceProblems(setup.voiceLine());
new SidebarStatus({ kernel, root: document.body, settings, store, chat, submissions, voice, frame, local });

const connection = document.getElementById('connection');
kernel.onStatus((status) => {
  connection.hidden = status !== 'unreachable';
  connection.textContent = 'Reconnecting to this computer…';
  connection.title = 'The kernel cannot be reached; the page connects again by itself';
  document.body.dataset.connection = status;
});

main.show(null);
sidebar.draw();
kernel.start();
setInterval(() => {
  host.check();
  sidebar.checkCreating();
}, LIMITS.tick);

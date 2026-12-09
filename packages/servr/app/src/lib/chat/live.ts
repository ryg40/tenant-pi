// The part of the Chatr inbox that loads after the list is drawn: the sockets of the waiting rows, the question
// cards, the open queue and the styles of the cards and of the owner rail. The first view of the phone draws the list
// without it (the 60 KB br mark of the first visit). The style sheet comes as a URL and a link of its own, so that
// SvelteKit does not load it with the route.
import liveCss from './live.css?url';

const link = document.createElement('link');
link.rel = 'stylesheet';
link.href = liveCss;
document.head.append(link);

export { CardState } from './cards.ts';
export { InboxSockets } from './sockets.ts';
export { default as QuestionCard } from './QuestionCard.svelte';
export { createOldestMover, followQueue, LINE_WORDS, revealItem, type QueueItem, type OldestMover } from './oldest.ts';

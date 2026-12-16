# Glossary

The words that the Walkr guides use. Each entry names a word to avoid in its place.
Walkr has two modes: Compare and Feedback. The words of the retired modes (Core, Double, Coinflip, Trainer) are in the glossary of the release tag `portable/20261122-548259a`.

## Compare

[Compare](docs/compare.md) shows 2 to 4 prepared options of one change for one pick.

**Option**:
One complete prepared alternative of a Compare session: a rendered HTML document or a text.
_Avoid_: Candidate, version

**Pick**:
The one option that the user selected and submitted, or none. The first submitted pick is final.
_Avoid_: Winner, keeper, vote

**Workflow**:
The type of a Compare session, for example `cfn-options` or `text-revision`. It names the display format and the steps of the agent.
_Avoid_: Mode

**Outcome**:
The short report of the agent on what it did with the pick.
_Avoid_: Result

**Session**:
One saved Compare record: the brief, the options, the result and the outcome.
_Avoid_: Run, review

**Session list**:
The list of saved sessions outside the archive. Sessions that need your answer come first.
_Avoid_: Dashboard, home page

**Archive**:
The sessions that the user took out of the session list. Each one keeps its record until the user restores or deletes it.
_Avoid_: History, trash

**Mirror**:
A persistent, read-only Compare page over a mirror root that holds copies of the session records of one or more computers ([mirror](mirror/README.md)).
_Avoid_: History mirror

## Feedback

[Feedback](docs/feedback.md) shows components, decisions and grill questions of one task as tiles for an answer each.

**Tile**:
The card of one item on the board of a Feedback session: folded (the title and one line) or unfolded (the whole item with its comment box).
_Avoid_: Card, panel

**Active unit**:
The open item that the owner works on: the first tile on the board, unfolded. After its answer the next open item becomes the active unit.
_Avoid_: Current item, focus item

**Done stack**:
The rows below the open tiles: the answered items and the items that the agent created as settled or skipped, the newest answer last.
_Avoid_: Settled stack, because `settled` is a status of an item

**Dock**:
The row below the board, outside its scroll: the receipt and, with two or more open items, the batch controls.
_Avoid_: Footer, sticky bar

**Fit**:
The zoom mode of a current HTML preview that shows the whole width of the document in its frame, at least 25%.
_Avoid_: Auto zoom, fit to page

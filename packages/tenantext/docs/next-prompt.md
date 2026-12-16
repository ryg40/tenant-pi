# Next-prompt suggestion

The `next-prompt` extension shows one suggestion in the empty Pi editor after a dummies report. The suggestion repeats the recommended next action of the final report. It is not a prediction of the intent of the user. The extension makes no model call, no network request, no user message and no session entry.

The extension is separate from the next-move chip of the context meter. That chip asks a decision server; see `nextMoveUrl` in [the context meter guide](context-meter.md).

## When the suggestion appears

All of these conditions must be true:

1. The session runs in the interactive terminal mode (`ctx.mode` is `tui`). Print, JSON and RPC modes get no suggestion.
2. The setting `enabled` is `true`.
3. Dummies is on for Pi: the dummies state file has `"pi": "on"`. The extension reads the state file of `skills/coordinator-skills/dummies/scripts/state.py` and never changes it. An absent, invalid or linked state file counts as off.
4. The session is a coordinator session. In a Herdr pane, the extension reads the pane name with `herdr agent get`, as `state.py` does. A name that ends in `-worker-<n>`, `-reviewer-<n>`, `-researcher-<n>` or `-scout-<n>` is a task session: it gets no suggestion. Outside Herdr, or with no role in the name, the start prompt of the session decides; a task session writes no dummies report, so the extension finds no suggestion.
5. The agent run settled (the Pi event `agent_settled`) and was not aborted. No work is active and no message is queued.
6. The editor is empty.
7. The final message of the current session branch is an assistant message that stopped normally, and it holds one valid report with one safe next action. See [The report syntax](#the-report-syntax).

The suggestion is faint text after the cursor. The keys:

| Key | Result |
| --- | --- |
| Tab | Puts the suggestion into the editor as a draft. Nothing is sent. |
| Enter | Unchanged. After Tab, Enter sends the draft as a normal message. |
| Each other key | Clears the suggestion and does its normal action. |

The suggestion clears when an agent run starts, when a session starts or changes, on tree navigation, on shutdown, and when the setting changes to off. It never replaces typed or queued text.

## If nothing shows

Check these conditions in order. These checks do not enable anything.

1. Check the package extension selection in the active Pi profile. It must load `extensions/next-prompt/index.ts`; any filters must permit it. See [One extension](../README.md#one-extension).
2. Check the DUMMIES state for Pi with `/skill:dummies status`. The Pi state must be on; the state of another harness does not count. `install.sh --dummies` turns it on; see [DUMMIES](../../../docs/guides/modules.md#dummies).
3. Check `Next-prompt suggestion` in `/tenantext settings`. Its `enabled` setting must be `true`.
4. Check the session role and mode. Only a coordinator in the interactive terminal (`tui`) qualifies.
5. Check that the run settled without an abort. Pi must be idle with no queued message.
6. Check that the editor is empty. Typed text prevents the suggestion.
7. Check the final branch message against [The report syntax](#the-report-syntax). It must be a normally stopped assistant message with one valid report.
8. Check the refusal conditions. Missing, ambiguous or `Next: None.` reports suppress the draft. So does any owner action, action condition, `Needs approval`, `Retired`, `Proposal` or `Blocked` item, or warning. A detailed report gives no state to the reader: there an owner action, a condition or a warning line (`**Warning:**` or `> **Warning:**`) anywhere in the message suppresses the draft.
9. Check the complete draft length and characters. The 100-character cap includes `Continue action <label>: `. An unsafe character anywhere in the block suppresses the draft; see [The report syntax](#the-report-syntax).
10. Check the editor line and available width. A different empty-line shape or too little room after the cursor hides the suggestion without shortening it.

## The report syntax

The extension reads the two report forms of the dummies skill: "Compact report syntax 2", section 6 of `skills/coordinator-skills/dummies/REPORT.md`, and "Detailed report syntax 2", section 3 of `skills/coordinator-skills/dummies/DETAILED.md`. It still reads "Detailed report syntax 1", the older detailed form that sessions which started before the change write. The one module that knows the syntax is `extensions/next-prompt/report.ts`. It chooses the syntax from the text alone and does not read the `format` value of the state file: a message with a `**REPORT n**` or `**OUTCOME**` head line is syntax 2, as before. It is ambiguous when it also holds a detailed action block: a `## Next`, `## Owner` or `## Agent` line with a competing line below it, after at most one empty line. A competing line holds no hidden character (see [Detailed report syntax 2](#detailed-report-syntax-2)). Below `## Next` it matches an action or `None.` pattern of syntax 1; below `## Owner` or `## Agent` it starts as an action row `- **[A]** `. A `## Next` heading over ordinary text leaves it syntax 2. Else a message with an action block of syntax 2 (`## Owner` or `## Agent`, at most one empty line, then an action row) is detailed syntax 2, and ambiguous when it also has a `## Next` line. An `## Owner` or `## Agent` heading over other text is a subject heading of syntax 1. Else a message with a `## Next` line is detailed syntax 1, or detailed syntax 2 with no action. The rules below are for compact syntax 2; [Detailed report syntax 2](#detailed-report-syntax-2) gives the detailed form.

Both syntax 2 forms allow context bullets directly under an action, without an empty line. Each starts with four spaces, a hyphen and one space. The reader keeps their texts in order in the optional `context` list of that action. The bullets count for the unsafe character check. They do not change the action label, actor, condition, text or draft. Older readers call a report with these bullets ambiguous.

- It reads only the text of the final assistant message. It skips lines in code fences and lines that start with `>`. A warning line counts in each syntax at any place of the readable lines, also after the block: a plain line that starts with `**Warning:**`, or a quote line that starts with `> **Warning:** ` outside a fence. It never reads tool output or an older message.
- A missing or ambiguous report gives no suggestion. So does `**Next:** None.`.
- Item numbers restart at `1`. Independent next-action labels restart at `a`, then continue after `z` as `aa`, `ab`, through `zz`, then `aaa`. Neither sequence has a count cap. A duplicate, skipped or reordered label makes the report ambiguous.
- Legacy compact syntax 1 reports (uppercase subjects) and mixed forms are rejected, without a fallback. Historical pages are not migrated.
- Action labels identify actions, not numeric subjects. The parser never joins them by position, label or a guess about prose.
- Only the first action is a candidate. Any owner action, any action condition, any `Needs approval`, `Retired`, `Proposal` or `Blocked` item, or any warning suppresses the whole report's suggestion. The extension does not skip to a later action.
- This conservative rule also suppresses safe independent actions beside unrelated approval or retired work. Without explicit safe linkage, silence is safer than implied authorization.
- The accepted text is one line of at most 100 characters. A longer candidate, or an unsafe character anywhere in the block, gives no suggestion. The extension never cuts a command, an identifier or a URL.
- An unsafe character is a control character (the tab too), a format character (Unicode category `Cf`: the zero-width, hidden and bidirectional controls are in it), U+2028 or U+2029. The extension tests the categories, not a list of code points. This rule serves both syntaxes, and it is wider than before: a syntax 2 block with a character such as U+2063 or U+00AD now gives no suggestion.

### Detailed report syntax 2

- The report is the result paragraph, quote warnings, numbered items in state sections (`## ✓ Done`, `## ✗ Failed`, `## » Running`, `## ! Blocked`, `## ? Not verified`), a `---` line, then `## Owner` and `## Agent`. The reader takes no state from the sections and items.
- Owner lines are `- **[A]** Decide: <text>` and `- **[B]** Do: <text>`; the reader gives them the actors `Owner decides` and `Owner`, so the owner-task rail keeps its row kinds. Agent lines are `- **[C]** <text>`. A condition is `*<condition>:* ` in italics after the label.
- Labels run from `A` in one sequence over both sections. `## Owner` stands before `## Agent`, each at most one time and each with one or more action lines. A `---` line stands directly before the first of them, after at most one empty line. Text between the two blocks, a missing `---` line, or a wrong label makes the report ambiguous. So does an Agent line whose text starts with `*` or with an actor word (`Agent`, `Owner`, `Owner decides`, `Decide` or `Do`, then `:` or `,`), and an action row after the last block, for example after an empty line. A `##` heading after the last block gives no report.
- With no action, the report ends with `---`, `## Next` and one line `None. <reason>`. The `## Next` heading and the `None.` line are the block of syntax 1; the `---` line is only in syntax 2, and the reader does not need it there.
- The draft needs a report with no `Decide` or `Do` action, no condition, no warning line (plain or quote), and no unsafe character from the first paragraph to the end of the last block. Then the first Agent action is the candidate.

### Detailed report syntax 1

- The extension reads the same lines: the text of the final assistant message, without code fences and quotes. A line ends at a line feed, with an optional carriage return before it.
- A message with more than one `## Next` line is ambiguous. So is a message with a hidden character in a readable line: an unsafe character other than the tab. A carriage return that is not before a line feed stays in its line, so it is a hidden character too. A message whose last `##` heading is not `## Next` gives no report.
- The Next block is the heading `## Next`, at most one empty line, then action lines `- **[A]** <actor>[, <condition>]: <action>` or one line `None. <reason>`. The block ends at the first empty line after its last line; the text after it gives no action.
- Labels are capital letters from `A`, in the same bijective base-26 order as the lowercase labels. The skill writes each `Owner` and `Owner decides` action before each `Agent` action, but the reader accepts both orders. A wrong label, an unknown line in the block, or no action and no `None.` line makes the report ambiguous. So does a heading as the first line after the `added:` line: the report then has no result paragraph.
- The draft needs a report with no `Owner` or `Owner decides` action, no condition, no warning line anywhere in the readable lines (a plain `**Warning:**` line or a quote `> **Warning:** ` line, also after the block), and no unsafe character from the first paragraph to the end of the block. Then the first `Agent` action is the candidate, with the same 100-character cap.
- The Travelr reader `packages/servr/server/travelr_job.py` gives the same class (a report or no report) by the same rules. It returns no actions, so it has no warning check. The two readers can differ for a format character that only one Unicode version knows, because Node and Python carry different Unicode tables; Travelr returns no actions.
- The detailed form has no state words, so the rule for `Needs approval`, `Proposal`, `Blocked` and `Retired` items has no equal. The skill carries that rule another way: an approval is an `Owner decides` action, and any owner action suppresses the draft.

The accepted text has the form `Continue action <label>: <action text>`, for example `Continue action a: Read the log of the failed check.` or, for a detailed report, `Continue action A: Read the log of the failed check.` The form is the function `acceptedText` in `report.ts`. The suggestion type exposes `action`, not a numeric item reference. Free text is not a permission system; normal safety and approval checks still apply after submission.

## Settings

The settings file is `<agent dir>/next-prompt/settings.json`. `/tenantext settings` has the row `Next-prompt suggestion`.

| Name | Type | Default | Meaning |
| --- | --- | --- | --- |
| `enabled` | boolean | `true` | `false` turns the suggestion off. The editor then stays the editor of Pi or of the other extensions. |

Proposal, for owner acceptance: the suggestion is available when dummies is on, and `enabled: false` is the explicit opt-out.

An invalid file shows a warning, and the defaults apply.

## The editor

The extension adds its editor only when it has a suggestion to show. It builds the editor from the factory that `ctx.ui.getEditorComponent()` returns, or from the Pi `CustomEditor` when no extension set one. It changes only the drawing of the empty line and the Tab key while a suggestion is on the screen. It never wraps its own factory. When the factory of another extension replaced or wrapped the own factory, the next suggestion wraps the factory on top again, and only that newest own layer acts. Pi removes extension editors on `/reload` and on a session change.

The faint text replaces the spaces after the cursor of the empty line. Before it draws, the extension checks that the line has the form of the Pi editor: spaces, the cursor, then spaces, with the same width after the change. When the check fails, or when the text is wider than the room after the cursor, no faint text shows. The line stays as the editor drew it, and Tab keeps its normal action. The extension never shortens the faint text.

## Compared with the manual next step

Without the extension, the owner reads the report and types the next prompt. The extension saves that typing only when the report's first action is an eligible Agent action; the suggestion repeats that action and adds nothing. It stays silent when any report action needs the owner or a condition, or when any subject needs approval or safe linkage is unavailable. A report that breaks the syntax gives nothing, and the owner types the prompt as before.

## Limits

- The suggestion repeats an action that the report states. It is as good as the report.
- A report that does not follow the syntax gives no suggestion. The extension does not repair it.
- Not verified: the suggestion with other editor extensions, and on a terminal without the faint attribute.

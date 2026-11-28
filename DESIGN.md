# Design system

Law for every page. Product context is in `PRODUCT.md`. Everything here is built: tokens in `frontend/tailwind.config.js` and `frontend/src/app.css`, primitives in `frontend/src/lib/ui/` (import `from '$lib/ui'`), every one shown in its states on the `/ui` route. If a primitive is missing, add it there and to `/ui`; do not style one-offs in a page.

Mode: Operate (a tool used daily to triage). Familiar over clever. Light theme only. Restrained colour: neutrals plus one blue.

## Rules

Do:
- One primary (`variant="primary"`) Button per screen, in `PageHeader` actions or the form's footer. Everything else is `secondary` or `quiet`.
- Use semantic colours (`bg-surface`, `bg-canvas`, `border-line`, `text-ink`, `text-ink-muted`, `text-ink-subtle`, `brand-*`, `status-*`), never raw `gray-*`, `blue-*` or hex in new code.
- Show every failed load with `ErrorNotice` plus a retry. Never swallow an error into an empty list. Show loading with `Skeleton` shaped like the content.
- Put view/filter state in the URL (`SegmentedControl param="view"`).
- Stick header-like and footer-like bars with `top-header` / `ActionBar`; content scrolls under them.
- Text in Lithuanian; use `format.ts` for prices, areas, plots, distances, dates and `plural`.
- A form that can lose what the owner typed uses `UnsavedGuard` with `unsavedDialog` (`lib/ui/unsaved.svelte.ts`, used by `/settings`, `FilterForm`, `/keywords`): `const guard = new UnsavedGuard(() => dirty)` and `<ConfirmDialog bind:open={guard.open} {...unsavedDialog} onconfirm={guard.proceed} />`. It asks when the form has changes and the owner leaves the page (link, Back, Forward, `goto`; the browser's own prompt covers closing the tab) or opens another form over it (`guard.ask`). It does not ask when nothing changed, for a link to the page he is already on, after a save, or for the form's own "Atšaukti" (`guard.bypass`): the owner already said discard.
- A dialog with a text field opens with focus in the field (the caret after any text); a dialog without one keeps focus on its close button, so a stray Enter or Space cannot confirm. `Dialog` does this itself; focus returns to the opener on close.

Don't:
- No cards inside cards, no boxes around things that need no box, no hover fills on non-interactive things, no decorative icons (an icon must add meaning), no gradients, no coloured side borders, no shadows on cards (shadows are for overlays only).
- No modal when an inline control will do. Dialogs are for confirmations and the note editor.
- No new fonts, no CDN, no component library.
- No second copy of a status colour: a status is always the same `Badge tone`.

## Tokens

Colour (Tailwind names):
- Neutral `gray-50..950` (cool grey). Roles: `canvas` page background (#f7f8fa), `surface` white (cards, header, inputs), `line` borders (#e3e6ec; `line-strong` #cdd2db on controls), `ink` text (#151a24), `ink-muted` secondary (#4f5667), `ink-subtle` hints (#6b7385, the lightest allowed for text, 4.7:1).
- Brand `brand-50..900` (blue, `brand-600` #2a58c4): primary buttons, selection, links, focus. The legacy `blue-*` and `gray-*` utilities map onto these scales on purpose.
- Status, each with `DEFAULT` (text/icon), `soft` (fill), `line` (ring), all 4.5:1 or better: `status-new` blue, `status-drop` green (price drop), `status-inactive` grey (ad gone), `status-hidden` muted violet, `status-favourite` gold, `status-warning` orange, `status-error` red, `status-success` green. Use through `Badge tone` or `bg-status-x-soft text-status-x ring-status-x-line`.

Type: system font stack (`font-sans`), Tailwind's scale used by role. `text-2xl semibold tracking-tight` page title (PageHeader), `text-lg semibold` section title, `text-base` reading text, `text-sm` body, controls and lists (the default for UI), `text-xs` captions and badges. Numbers that are compared use `tabular-nums`. Body copy max `max-w-prose`.

Spacing: Tailwind 4 px steps. Gaps 2 / 3 / 4 between related things, 6 / 8 between sections, `py-5 sm:py-6` page header, card padding `p-4 sm:p-5`. Page column: `.page-container` (max 72 rem, `px-4 sm:px-6`). Header height token `h-header` / `top-header` (3.5 rem).

Radii: `rounded-control` 8 px (buttons, inputs, selects, menu items), `rounded-card` 12 px (cards, dialogs, toasts), `rounded-full` (badges, chips). Shadows: `shadow-raised` (the active segment, switch knob), `shadow-overlay` (menus, dialogs, toasts). Focus: one global ring, 2 px `brand-500` outline with 2 px offset on `:focus-visible`; do not restyle it. Motion: 150 ms colour transitions only; reduced motion is honoured.

Controls are 40 px tall (`md`), 32 px (`sm`, dense toolbars only). Touch targets stay at 40 px.

## Shell (`routes/+layout.svelte`)

Sticky header, 56 px: brand "NT Paieška" ("NT" on a phone), primary nav Skelbimai `/listings`, Peržiūra `/triage`, Eiga `/progress` (the header label of the page titled "Mano eiga"), Žemėlapis `/map` (active = ink text plus 2 px brand underline), then `AttentionIndicator`, then "Daugiau" (a menu button on a phone). "Daugiau" is a menu of three groups, each heading named for what it holds and never like one of its links:
- Paieškos nustatymai: Filtrai `/filters`, Nemėgstamos vietos `/locations`, Raktažodžiai `/keywords`, Dublikatai `/duplicates`.
- Sistema: Veikla `/activity`, Nuskaitymai `/scans`, Svetainės `/sites`, Nustatymai `/settings`.
- Ankstesni puslapiai (the legacy pages, kept on purpose): Pradžia `/`, Atranka `/finder`, Paieška `/search`, Paieškos `/searches`, Prioritetai `/preferences`.

`/search` hides the header (full-screen map). On a phone of the home Wi-Fi (`macOnlyShown()` false) the indicator and "Daugiau" are not shown. Every nav link, the menu button and the indicator have a hit area of at least 40 × 40 px at 390 px (the visible pill stays 32 px inside its 40 px link); nav text is `text-xs` on a phone, `text-sm` from `sm`. Pages render inside `<div id="content">`; do not add another `<main>` wrapper in new pages beyond one per page.

Needs-attention indicator: set `attention.count` (from `$lib/ui`) and the header shows a warning pill linking to `attention.href` (`/scans`). It renders nothing at 0.

Pinned page header: `PageHeader sticky` pins the whole header from `sm` up. On a phone it pins only one compact row (title and actions on one line) and only when the page gives actions to keep within reach; the paragraph scrolls away. A page with no actions pins nothing on a phone.

Page skeleton:

```svelte
<PageHeader title="Skelbimai" description="..."> {#snippet actions()}<Button variant="primary">...</Button>{/snippet} </PageHeader>
<div class="page-container pb-12"> ...content... </div>
```

Sticky toolbar under the header (filters, view switch): `<ActionBar position="top">`. Sticky save/bulk bar: `<ActionBar>` (bottom).

## Primitives (`$lib/ui`)

- `Button` variant `primary|secondary|quiet|danger`, size `md|sm`, `loading`, `disabled`, `icon`, `href` (renders a link), `block`, `type`, `onclick`.
- `Badge` tone `neutral|new|drop|inactive|hidden|favourite|warning|error|success`, `icon`.
- `Chip` bindable `pressed`, `count`, `disabled`, `onclick` (toggle chip, `aria-pressed`).
- `SegmentedControl` `options` (`{value,label,count?}`), `label`, bindable `value`, or URL mode `param` + `defaultValue` (options are links; keeps other query params, drops `page`), `onchange`.
- `Field` `label`, `hint`, `error`, `required`; its child snippet gets `a` to spread onto the control: `{#snippet children(a)}<TextInput {...a} bind:value />{/snippet}`.
- `TextInput` bindable `value`, `invalid`, any input attribute. `NumberInput` bindable `value: number|null`, `unit` ("€", "m²", "a", "km"), `min`, `max`, `step`, `invalid`. `Select` `options` (`{value,label,disabled?}`), bindable `value`, `placeholder`, `invalid`.
- `TagInput` bindable `value: string[]`, `minLength`, `maxLength`, `maxItems`, `invalid`; use inside `Field` (Enter, comma or space adds a word, Backspace removes the last).
- `Checkbox` bindable `checked`, `label`, `description`. `Switch` bindable `checked`, `label`, `description`, `disabled`, `onchange`.
- `Card` `as`, `padding` `md|none`, `muted` (inactive or hidden items).
- `PageHeader` `title`, `description`, `back` (`{href,label}`), `actions` snippet, `sticky`.
- `EmptyState` `title`, `description`, `icon`, `actions` snippet.
- `ErrorNotice` `title`, `error` (any thrown value) or `message`, `onretry` (return the promise; the button spins).
- `Skeleton` `variant` `line|block|circle`, `width`, `height`, `lines`.
- `Dialog` bindable `open`, `title`, `description`, `size` `md|lg`, `onclose`, children, `actions` snippet (bottom sheet on a phone). `ConfirmDialog` bindable `open`, `title`, `message`, `confirmLabel`, `cancelLabel`, `tone` `primary|danger`, `onconfirm` (async; a throw shows an error inside and keeps it open).
- `Lightbox` bindable `open`, bindable `index`, `photos` (URLs; may grow while open, the index stays), `title` (alt text "{title}, nuotrauka N iš M"), `onclose`. Full-screen photo viewer on a native `<dialog>`: arrows (wrap round), counter, thumbnail row, Esc, arrow keys, swipe, a click on the bare backdrop closes, focus returns to the opener. Only mounts its content while open. The ad page opens it from the big photo (`lib/listings/PhotoViewer.svelte` `onopen`).
- `toast.show|success|error(message, { actionLabel, onaction, duration })` from `$lib/ui`; `<Toaster/>` is mounted in the layout. Use an `actionLabel: 'Atšaukti'` toast for undo. A toast with an action lasts 10 s, an error 8 s, the rest 5 s; the clock of a toast with an action stops while the pointer or the focus is on it and runs on when both leave (a plain toast keeps its time). Alt+Z moves focus to the newest toast's action from anywhere (Esc on a toast closes it); both give focus back to where it was. Toasts stack above the page's pinned bottom `ActionBar` (it reports its height, `lib/ui/bars.svelte.ts`), so one never covers a pinned bar; a new bottom bar is an `ActionBar`, not a hand-made fixed strip.
- `LiveScreen` `shown`, `available`, bindable `viewOnly`, `socketPath` (default `/live-browser/socket`), `preview` (draw a state without connecting; `/ui` only), `label`. The live browser's screen: a status line, a "Tik žiūrėti" switch and a "Visas ekranas" button, then the remote screen scaled to fit (1366×900, `bg-ink` letterbox). States `hidden` (renders nothing, never connects), `connecting`, `connected`, `reconnecting` (every 1.5 s while shown), `unavailable` (a notice). The client (`@novnc/novnc`) is loaded the first time it is shown. The UI calls it "Gyva naršyklė" and never names the protocol. Used on `/activity`.
- `ActionBar` `position` `bottom|top`. `Icon` `name`, `size`, `filled`, `label`. `AttentionIndicator` (layout only).
- Helpers: `cx`, `formatPrice`, `formatNumber`, `formatArea`, `formatPlot`, `formatDistance`, `formatDate`, `formatRelativeDate`, `plural`. API: `lib/api/http.ts` `getJson`, `sendJson`, `buildQuery`, `ApiError`, `errorMessage`.

## Status vocabulary

new = `Naujas` blue; drop = `Kaina krito` green; inactive = `Neaktualus` grey and the card uses `muted`; hidden = `Paslėptas` violet with `eye-off`; favourite = `Mėgstamas` gold with a filled `star`; warning = orange; error = red. Do not invent other colours for these meanings.

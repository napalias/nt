# Product

<!-- impeccable:product-schema 1 -->

> Source: the owner's brief for the design-foundation task. The interview step was not run (the owner is away and no question tool was available). Everything below is from that brief; nothing is invented.

## Platform

web

## Users

One person: the owner, looking for a home or a land plot to buy and live on, in western Lithuania (Kretinga district today). Private tool on his own machine: one user, no login, nothing published. He opens it daily, mostly on a laptop, sometimes on a phone or tablet. The job each visit is triage: scan the new ads, hide areas he does not want, favourite and annotate the good ones, open the original ad.

## Product Purpose

Collects ads from portals, brokers and local boards into one categorised list so he does not have to check every site by hand. Success: a daily visit takes minutes, and nothing worth seeing is missed or buried under places he already ruled out.

## Positioning

A personal triage list over many sources, with property data (permits, planning, restrictions) on the same map. Government sites are siloed; portals only show their own ads.

## Operating Context

- UI text is Lithuanian. Code, comments and commits are English.
- Local only: one user, no auth, nothing deployed or shared. No runtime requests to third-party font or asset CDNs.
- The owner reviews the live result in a browser and gives feedback as annotated screenshots, so visual quality and consistency matter more than novelty.
- Every listing links back to its original ad; government data cites its source (see CLAUDE.md "Data principles").

## Capabilities and Constraints

- Stack is fixed (CLAUDE.md): SvelteKit with Svelte 5 runes, Tailwind only (no component library), MapLibre GL.
- Screens: listings list (views Visi / Nauji / Mėgstami / Paslėpti), map, saved filters, keyword scoring, disliked locations, settings, scan health. Older pages stay: home, finder, search (full-screen map, no nav), searches, preferences, property detail.
- Must work on laptop, tablet and phone (down to 390 px wide).

## Brand Commitments

Stated UI preferences, binding: one dominant primary action per screen with quiet secondary controls; consistent styling (same borders, equal widths, no needless boxes, icons or hover fills); header and footer elements pinned (sticky) while content scrolls.

## Evidence on Hand

No testimonials, metrics or brand assets exist or are needed. Do not fabricate any.

## Product Principles

1. Triage speed first: the new and the actionable come first; what he has ruled out stays out of the way but is recoverable.
2. One primary action per screen; everything else is quiet.
3. Never swallow an error: every failed load says what failed and offers a retry.
4. One visual vocabulary across every screen; a control looks and behaves the same everywhere.
5. Nothing is ever lost: hiding, removing and undoing are flags, not deletes.

## Accessibility & Inclusion

Keyboard-usable, visible focus, 4.5:1 text contrast, touch targets of at least 40 px. Respect reduced motion.

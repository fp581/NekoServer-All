# Accessibility

NekoServer should be usable by everyone who runs a home server, whatever aids they use. This page says what works today, what is known not to work well yet, and how to tell us about a problem.

## Ways to set up

- **In a terminal.** Setup asks plain-text questions, one at a time, and works with a terminal screen reader (for example Orca, or Speakup on a console). Every choice can also be written in `my-config.json` ahead of time, and setup can then run without any questions.
- **In the setup window.** The window in the browser is a guided version of the same questions. It has labelled steps and theme buttons, but it has had less accessibility work than the dashboard (see below).

## The dashboard

- Works in any current browser, on the server, a computer or a phone, and follows the browser's zoom.
- Uses Atkinson Hyperlegible, a font made to be easy to read for people with low vision.
- Follows the system's light or dark choice, with a button to switch.
- Starts with a "Skip to content" link for keyboard and screen-reader users.
- Turns its animations off when the system asks for reduced motion.
- Buttons and switches have names a screen reader reads out, problems are announced as alerts, and Ask Neko's answers are read out as they arrive.
- Can be used with the keyboard: every button and link can be reached with Tab, and the focused one is outlined.

## Known gaps

- The setup window has not yet been checked with a screen reader from start to finish. If it gets in your way, setup in a terminal asks the same questions.
- The dashboard's small hardware charts are hidden from screen readers. The current numbers are written next to them as text, but the history the charts show is not described.
- No full audit against WCAG (the web accessibility guidelines) has been done yet.

## Reporting a problem

If something is hard or impossible to use with your screen reader, keyboard, zoom or another aid, please open an [accessibility issue](https://github.com/fp581/NekoServer-All/issues/new?template=accessibility.yml). Say which page or step, what you use, and what stopped you. Accessibility problems are treated as bugs.

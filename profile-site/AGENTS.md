# Prototype Instructions

Run the local server yourself and open the preview in the browser available to this environment. Do not give the user server-start instructions when you can run it.

Before making substantial visual changes, use the Product Design plugin's `get-context` skill when the visual source is unclear or no longer matches the current goal. When the user gives durable prototype-specific design feedback, preferences, or decisions, record them in `AGENTS.md`.

When implementing from a selected generated mock, treat that image as the source of truth for layout, component anatomy, density, spacing, color, typography, visible content, and hierarchy.

Build app UI in `src/`. Keep `.openai/hosting.json`, `worker/index.js`, `scripts/prepare-sites-build.mjs`, and `tests/sites-worker.test.mjs` intact so the same local prototype can be handed to Sites. Before a Sites handoff, run `npm run build` and `npm run test:sites`; the build must leave `dist/client/index.html`, `dist/server/index.js`, and `dist/.openai/hosting.json`.

## Editorial direction — 3 November 2026

Use the public S8-VOICE-001 guide at https://docs.system8.com.au/writing-style-standard/. Retain Dylan’s practical Whirlpool voice and the curiosity in his user-confirmed aspirationz writing. Give concrete observations, questions and checks. Keep music and sound visible beside systems work. Describe design requirements separately from deployed capabilities, and retain necessary privacy, permission and recovery boundaries.

Netlify builds this directory and publishes dist/client. Preserve the recovered public/_headers and public/_redirects and the /sites/ directory.

## Public homepages — 9 November 2026

Keep the domains distinct. The portfolio is Dylan's concise, printable résumé with consulting and training enquiries. The main System 8 domain opens Signal Run and links to the public projects. Each homepage should have its own canonical URL and render its links and headline in the initial HTML. Preserve the network directory and keep it usable without playing.

## Portfolio portrait — 8 December 2026

Use the portrait generated from Dylan's supplied reference photos as the full-page background, behind the header and all portfolio content. Dylan explicitly corrected the bounded hero portrait and the standalone mobile photo: the image must remain a continuous page background on desktop and mobile while content scrolls over it. Keep the portrait visible, use translucent surfaces for text readability, and preserve the compact, photo-free résumé print view. This change applies to the portfolio homepage; retain Signal Run as the separate System 8 homepage.

## VoIP News editorial direction — 24 December 2026

Write for the engineer who would forward a good debugging story to a mate. Pick one incident from an original report or a verified local test. Follow the interesting detail through the system until the reader can see its consequence. Attribute the run, keep exact field values when they matter, and give an opinion the reader can test. Reserve first-person war stories for the person who did the work. In a daily shortlist, give the strongest item room to breathe and keep the others short.

For a platform story, call the software the agent. Hermes is the bot framework underneath. Identify LiveKit and the exact transport in the method when they were used. For original VoIP News tests, run traffic through a live, isolated LiveKit room and show the input, a receiver-side observation and the downstream outcome. A carrier call needs a carrier leg. Attribute external results to the team who ran them. End a field report with the result in hand and what it taught the operator. A dry line that could have come from the incident's IRC channel is welcome when the facts earn it.

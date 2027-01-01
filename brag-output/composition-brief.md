# Hyperframes Composition Brief: FieldOps AI

## Objective
A short launch-style brag video for FieldOps AI.

## Output
- Composition directory: `brag-output/composition/`
- Rendered video: `brag-output/brag.mp4`
- Format: landscape — 1920x1080, 30fps
- Duration: 25s

## Source Material
- Primary files read: README.md, `.docs/01`, ADR 0017, `frontend/src/index.css`, `progress-pipe.tsx`, `progress.ts`, `picture.tsx`, `slide.tsx`, and a complete run of the app in its local mode with demo people
- Product name: FieldOps AI
- Strongest claim: "Nothing happens until you decide."
- Key UI to recreate: the progress pipe, the amber card, the technician list, the slide
- Copy that must appear verbatim:
  - Report this problem? / This will be saved: / Send report / Don't send it
  - Decide next / Approve / Who can do it, best fit first / Choose Amir Raza
  - Start the work / Is the problem fixed? / Yes, it is fixed / Cleaned the drain line.
  - Is it fixed? / Yes, it's fixed / No, still a problem / Good to hear!
  - Reported, Accepted, Technician found, Work done, Finished

## Creative Direction
- Tone preset: polished. Direction: one leak, followed to the end
- Angle, hook, outro: see `brag-plan.md`
- Avoid: generic SaaS language, abstract filler, device mockups, a redesign of the app

## LOOK
Flat color worlds (#a6e6df, #c6d3fa, #ff9555, then liquid #1bb2ab), ink #0f1d20. Gabarito 700 at 84px for captions and 800 at 236px for the name; Geist 400–600 for the interface at twice its real size. Real radii of the app, doubled. BANNED: gradients on the ground, glows, glass behind text, particles, floating loops, dark mode, click rings.

## Persistent layer
AC (top left), drip column (x = 168) and the pipe (bottom) stay through all worlds. Fill levels are the real ones of `progress.ts`: 12, 30, 40, 52, 64, 78, 88, 100.

## Audio
- Music: `assets/music/happy-beats-business-moves-vol-12-by-ende-dot-app.mp3`, volume 0.34, fade-out 1.2s
- Cue source: bundled preset. Beat locks: 8.74, 17.47, 22.93
- Audio-reactive: subtle, the light on the liquid
- SFX: drops for drips, keys for typing, clicks for presses, a slide for the slide, one bell, one soft hit for the name

## Requirements
Text readable, `hyperframes check` with zero errors, everything local.

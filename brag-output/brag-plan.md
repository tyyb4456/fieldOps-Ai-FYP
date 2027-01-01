# Brag Plan: FieldOps AI

## What is this app?
Chat-first field-service coordination. A customer says what is broken, an admin approves and picks a technician, the technician does the job, and the customer is asked whether it is fixed. The assistant prepares; a person presses the button.

## The angle
An air conditioner drips. The drips fall into a glass pipe. In the real app, that pipe *is* the repair: it fills from "Reported" to "Finished", the same for every role (ADR 0017). So the leak itself fills the progress bar. When the pipe is full, the dripping has stopped.

The complaint is in Roman Urdu, because that is how the customers write.

## Hook (first 2-3 seconds)
A big AC drips on aqua. A message types itself: "AC se pani tapak raha hai. Kamra 204." English under it: "The AC is dripping. Room 204."

## Key moments (the middle)
- The amber card "Report this problem?" with the customer's own words in it, and a button to press.
- The admin approves, and the list "Who can do it, best fit first" puts Amir Raza on top.
- The technician *slides* to start, because a touch in a pocket must not do it.

## Outro / punchline
The liquid rises out of the pipe and fills the frame. The AC blows cold air again. "FieldOps AI. From "tapak raha hai" to "it's fixed"."

## User flow worth showing
Message → card → **Send report** → **Approve** → **Choose Amir Raza** → **slide: Start the work** → report → **Yes, it's fixed**. All screens are rebuilt from a real run of the app with its demo people.

## Tone
- Preset: polished
- Creative direction: one leak, followed to the end
- Interpretation: calm copy and big flat color worlds, with quick product actions inside them. The joke is small and physical (the drip), never in the claims.

## Format: landscape — 1920x1080, 30fps
## Duration: 25 seconds

## Visual identity (from the project)
- Worlds: customer #a6e6df, admin #c6d3fa, technician #ff9555 (the `--area` colors of the roles)
- Accent: liquid #1bb2ab (light #90f0dd, deep #178c89); amber #fddb72 only for "this waits for you"
- Text: #0f1d20; buttons #005766
- Display font: Gabarito Variable; body font: Geist Variable (both shipped by the app)
- Strongest visual element: the progress pipe and the drawing of the AC

## Share copy (draft)
An AC drips in room 204. One message, one tap, one slide, and it's fixed.

## Audio direction
- Role: warm bed with sparse, motion-matched accents
- Music: happy-beats-business-moves-vol-12 (steady and clean), from 0.0s, volume 0.34, fade-out over the last 1.2s; the finished mix is raised to about -16 LUFS
- Music cue guidance: preset read, 110 BPM. Strong cues used: 8.74s (to the admin), 17.47s (to the customer), 22.93s (the last line). Scene changes sit on the bars: 4.39, 8.74, 13.11, 17.47, 21.84.
- Audio-reactive treatment: subtle; the light on the liquid follows the RMS of the music
- SFX posture: sparse; drops landing in the pipe, keys, real presses, one bell for "fixed"
- Restraint rule: no whoosh on cuts, no sound without something visible that makes it

## Storyboard

### Scene 1 — The drip — 4.4s (0.00–4.39)
Aqua. Big AC, water falls from it into the empty pipe below. The message types out as one big chat bubble, then its English meaning.
Sequential/interaction: yes — typed letter by letter; drips land on beats
Audio intent: small, wet, a little annoying
Transition mood: soft (the bubble shrinks into the chat) → Scene 2

### Scene 2 — The card — 4.3s (4.39–8.74)
The amber card "Report this problem?" with equipment and the customer's words. Caption: "Nothing happens until you decide."
Sequential/interaction: yes — pointer presses "Send report"; the pipe fills to Reported
Transition mood: iris out of the press → Scene 3

### Scene 3 — The admin — 4.4s (8.74–13.11)
Periwinkle. "Decide next" with Approve, then "Who can do it, best fit first". Captions: "An admin approves it." / "And picks who goes."
Sequential/interaction: yes — press Approve; the names arrive; press "Choose Amir Raza"
Transition mood: iris out of the press → Scene 4

### Scene 4 — The technician — 4.4s (13.11–17.47)
Orange. The dark job card with "Start the work". Captions: "Slide to start. A pocket can't." / "Write down what you see and do."
Sequential/interaction: yes — the thumb slides; then the report: "Yes, it is fixed", "Cleaned the drain line."
The last drip falls here.
Transition mood: iris out of the press → Scene 5

### Scene 5 — Is it fixed? — 4.4s (17.47–21.84)
Aqua again. Amber card "Is it fixed?". Caption: "The customer gets the last word."
Sequential/interaction: yes — press "Yes, it's fixed"; the pipe is full; "Good to hear!"; cold air comes out of the AC
Transition mood: the liquid becomes the world → Scene 6

### Scene 6 — The name — 3.2s (21.84–25.00)
Ink on liquid. AC, "FieldOps AI", the line, and "Chat-first field-service coordination."

**Music mood for this video:** upbeat, steady
**Audio summary:** A dripping tap of a rhythm that turns into presses, one bell when it is fixed, then the name.

## People and data
Everybody and everything on screen is the made-up demo data of the repository (Green Valley Hotel, Amir Raza, CoolCo CC-200). No customer data, addresses, or times.

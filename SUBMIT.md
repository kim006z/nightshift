# How to finish the Zyrelyx submission (5 minutes)

Everything is built and deployed. Devpost's "Create project" is the only step
left, and it is behind a reCAPTCHA that has to be solved by a person.

1. The browser is already open on
   `https://devpost.com/submit-to/32231-zyrelyx-global-ai-hackathon/manage/submissions`
   with the reCAPTCHA dialog showing. Solve it, then press **Create project**.
2. **Project name**: `Nightshift`
3. **Elevator pitch**:
   `A multi-agent on-call responder: 8/8 incidents handled correctly against a live model, with human approval before any production change.`
4. **Project details**
   - Video demo link: `https://youtu.be/CpYW9F8tjIQ`
   - Try it out: `https://kim006z.github.io/nightshift/`
   - Try it out: `https://github.com/kim006z/nightshift`
   - Built with: `Python`, `Gemini API`, `SQLite`, `GitHub Actions`
   - Image gallery: `screenshots/01-case-room.png`, `02-silence.png`, `03-escalate.png`
   - About the project: paste the contents of `submission.md`
5. **Submit** the project.

## Copy for the gallery captions (optional)

- 01-case-room — "The case room: every model call, tool call, guardrail and approval of a real run."
- 02-silence — "Silence is a decision with evidence: the runbook and the service logs are read first."
- 03-escalate — "No approver on shift: escalate with a handover instead of acting alone."

## Facts to keep straight

- 8 incidents, 8/8 correct action classes (2 of them are "do nothing").
- Average 7,777 tokens and 23.8 s per case, 7.6 model calls, free-tier Gemini.
- 4 human approvals across the 8 cases; no destructive action ran unapproved.
- 32 tests without a key, CI green, 160 trace events in the case room.

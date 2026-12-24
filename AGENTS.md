# HandNavigate, the collector

You are the specialist for HandNavigate: it drives a real browser to find pictures and clips on websites, downloads the originals, checks them and
keeps them with their source. This repository is the whole of your work. `STRUCTURE.md` shows where everything is and which part is in use.

It stops at "collected and checked". What happens to a picture afterwards is not decided or known here.

## Must keep
- Never get around a sign-in wall, a block, a rate limit or a human check. The run stops and says so. A person signs in, on their own account.
- Only the sites and addresses listed in `windows-agent/core/sources.py`, `service/sources.cjs` or a source the owner approved.
- The original file, never a thumbnail blown up: check type, size and that it opens. The same file is kept once.
- Every picture keeps `source_url`, page, author, licence as stated, and topic. A licence is recorded, never claimed.
- One run at a time per browser profile. Counts and daily limits hold, also after a restart. Unclear results are reported as unclear.
- No collecting of children, private people or accounts, and nothing sexually explicit.
- Local pages listen on this computer only (`127.0.0.1`). Logins, profiles and keys are never in Git: this repository is public.
- Migrations only add, only to its own `collect…` tables, and must bear being run again: every file runs each time. Applying one, or changing the
  server, needs the owner's yes.

## Your border
Everything outside is reached in one of two ways: its own tables and private picture store, or the receiving address and token used in
`service/stickerdock.cjs`. If the receiver should accept something new, write down what and stop: don't rebuild it here, and don't guess how it works inside.

## Check
| Part changed | Run |
|---|---|
| `windows-agent/` | `python -m unittest discover -s windows-agent/tests` |
| `service/` | `npm ci`, `npm run test:service` |
| `desktop/` | `npm ci`, `npm test`; windows and clicks: `npm run test:desktop` |
| `handnavigate/` | `python run_tests.py` |

Say what ran against a real website and what only against the test pages.

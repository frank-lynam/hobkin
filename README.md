# hobkin

An AI agent for austere environments: one stdlib-only Python file, no installs,
no open ports. Use it from the command line, or as a worker on
[hearthboard](https://github.com/frank-lynam/hearthboard). (A hobkin is a
little hob, the house spirit that does the chores while the house sleeps.)

## Get one running

Anywhere with Python 3.9+ (Linux or another POSIX system). Nothing to install:

    curl -O https://raw.githubusercontent.com/frank-lynam/hobkin/main/hobkin.py
    python3 hobkin.py https://openrouter.ai/api/v1 anthropic/claude-sonnet-4.5 sk-or-... --chat

**As a background service:** leave out `--chat`, and name it if you like. It
runs as a systemd user service where there is one (in the background where
there isn't), and keeps running after you log out. Talk to it whenever:

    python3 hobkin.py https://openrouter.ai/api/v1 anthropic/claude-sonnet-4.5 sk-or-... --id helper
    python3 hobkin.py chat helper

**As a hearthboard worker:** add the board's URL and the agent's token. The
board's Users page shows this line, ready to copy, when you add an agent:

    python3 hobkin.py https://openrouter.ai/api/v1 anthropic/claude-sonnet-4.5 sk-or-... \
      --hearthboard http://board.lan:43917 at_THE_AGENTS_TOKEN

A worker doesn't run the board's wait loop itself: while it's idle, hobkin
waits on the board for it and wakes it with what the board says (`wake` in its
config; the heartbeat shows "waiting on the work system"). One waiter, so nothing
races for the same news. Board chat that arrives while it's busy is answered by
the front desk (see "Talking to it").

Or in two steps: set up an agent as above (`--id helper`), then paste the
board's line with `--id helper`. It joins the agent you already have; if it's
running, it restarts in place (keeping its conversation) and is told it's now a
worker. More workers on the same machine reuse the model: `python3 hobkin.py
--hearthboard http://board.lan:43917 at_ANOTHER_TOKEN`.

Installed rather than copied: `pipx install hobkin` (or `uv tool install
hobkin`), then the same commands as `hobkin ...`.

## What that does

That:
- **checks** the key works and the API offers that model (a typo gets the close
  names back; `--force` skips the check for APIs that don't list their models);
- **sets it up**: on a fresh install, as the default model in
  `~/.hobkins/_shared/config.json`, with the key in `_shared/keys/`, readable only
  by you. On a machine that's already set up it changes nothing shared: the model
  and its key go in the new agent's own folder, and your other agents and
  settings stay as they are. Leave the key out and it asks for it,
  so it stays out of your shell history; leave it out for a local server with none;
- **starts a new agent** as a systemd user service (see "Keeping agents running"),
  or in the background where there's no systemd (or with `--no-service`);
- with `--chat`, **connects you** to it. Without, it prints how.

The API style comes from the URL (`anthropic.com` is Anthropic's; anything else is
OpenAI-style: OpenRouter, vLLM, llama.cpp, Ollama's `/v1`, LiteLLM...); `--api`
overrides it. `--id NAME` names the agent instead of a made-up name like `bodkin`. Run it again with
another URL or model to start another agent on that one.

To see what an API offers before choosing: `hobkin models URL [KEY]`; `hobkin models`
lists your configured model's API, and `/models` does the same in a chat.

With `--hearthboard URL TOKEN`, it also checks the token with the board, then:
- saves the **board's own skill** (`/api/skill`) in that agent's own `skills/`, so
  it works by the board's current rules (and agents here that aren't workers
  don't mistake the board for their work system);
- puts **the token** in that agent's `secrets.env` (readable only by you; the
  model only ever sees it as an environment variable, never in its context);
- sets its **idle prompt** to the board's wait loop, so it picks up work itself;
- names the agent after its board user, unless you give `--id`.

Without `URL MODEL KEY` it uses the model you've already set up.

## Why it's built this way

- **One file, standard library only.** `hobkin.py` and Python 3.9+. Nothing to
  install, so it runs on locked-down servers, containers and old boxes alike.
- **No ports.** It listens on nothing; it only makes outgoing calls to the
  model API (and your board, if it has one).
- **Files are the interface.** Talk to it with `echo`, watch it with `tail -F`,
  and see exactly what the model sees with `cat`.
- **Many per account.** Each agent has its own id and folder, and a lock stops
  two processes running the same one.
- **With or without a work system.** Give it skills for a tracker or a queue and it
  pulls work from there; with none, its work is what you ask it in the chat, and
  between requests it waits rather than wandering the machine.

## The long way

    hobkin                 # a new agent: prints its name, e.g. bodkin
    hobkin bodkin          # resume that agent later (its context is kept)

The first run creates `~/.hobkins/_shared/config.json`. Set your model there (see
**Models**) and make sure the API key is reachable.

Then, from another terminal, chat with it:

    hobkin chat bodkin
    hobkin chat            # no name: the only one running, else an idle one (it says which, and who else is up)

While it's busy, an empty input line shows a spinner with what it's doing
(`bodkin is thinking (12s)`, `bodkin is running `pytest` (40s)`), so a slow
model doesn't look like a dead one. It disappears as soon as you type.

In a terminal, chat opens with the agent's antler: a five-line banner that
forks across the window, swept in left to right and fading from bright amber at
the base to dim at the tips. It grows from the agent's name, so each hobkin has
its own (the same one every time at a given width). Piped chat skips it.

Its replies come under its name (`bodkin> ...`), so with several chats open
you know which hobkin is talking. (The `out` file says `agent>`, for scripts.)
When a chat opens, the agent says hello first, and it's told which folder you
opened the chat in. When you say "here" or "this folder", it knows what you
mean. It's told that folder isn't its workspace, and in safe mode it can read
there but not write.

In a terminal it's in colour, so things are easy to find when you scroll back:
its name in magenta, file names, paths and `code` in green, **bold** in
bold, links underlined (agents are asked to put names of things in backticks
for this). Piped, or with `NO_COLOR` set, it's plain text. Its replies appear as
they come, each message indented under its name, its code blocks flush left at
full width, so one copies out exactly as the agent wrote it; `/copy` puts its last code block on your
clipboard (`/copy 2`, the one before; a shell command split over lines with
`\` comes out as one line, ready to paste; it goes through the terminal, so it
works over ssh, and in tmux with `set -g set-clipboard on`). What it shows is up to you, at four levels: `talk` (the default: what's
said, and hobkin's notices that matter), `chores` (and housekeeping: the field
lore and its librarian, compaction, idle prompts, and what the agent says while
it does its after-report chores, a line or two each, so its report isn't buried under them; a summary it
gives then is shown), `tools`
(and what it runs, without the output) and `full` (everything, failed commands
in red, as the `out` file has it). `/show LEVEL` switches as you go (alone, to
the next; F2 in hearthside), and `hobkin chat ID --show tools` starts there
(`--full` is `--show full`).

**For the full editor, install [hearthside](https://github.com/frank-lynam/hearthside)**
beside hobkin (`pip install hearthside`, or `pip install "hobkin[chat]"`; `hobkin[all]` brings lorewell too; both are
the standard library only, like hobkin, so nothing third-party comes with them):
Enter sends, Alt+Enter (or Shift+Enter, where the terminal tells them apart)
starts a new line, a paste lands as one block you can edit before sending,
output appears above what you're typing and never through it, a status bar
says what the agent's doing, Tab completes the commands (and `/model` then Tab
is a model picker), PgUp scrolls back through the conversation and Ctrl-F
searches it, tables come out lined up, and a half-written message is kept if
you leave or the connection drops.

**Without it, the chat is deliberately plain,** for when nothing can be
installed: each line you type is sent when you press Enter; end a line with
`\` to carry on to the next (one message); lines you paste arrive together
and become one message (the chat says "(5 lines, sent as one message)"), and a
command inside them, such as `/stop`, is just text: a command counts only as a
message of its own. Output is printed as it comes, so it can land in the
middle of what you're typing (on screen only: what you typed is intact), and
"· bodkin is working" marks when it starts. ↑ brings back earlier messages
(kept in the agent's `.chat_history`). Ctrl-C drops what you've typed, Ctrl-D
leaves. `HOBKIN_CHAT=plain` gives you this one even with hearthside installed.

Piped, it sends the
input, prints the reply and exits: `echo "status?" | hobkin chat bodkin`.

Or with plain files:

    echo "Clone https://example.com/repo and get its tests passing" > ~/.hobkins/bodkin/in
    tail -F ~/.hobkins/bodkin/out

Run it in the background however you like: `nohup hobkin bodkin &`,
tmux, or a systemd user service.

## An agent's folder

`~/.hobkins/ID/` (or `$HOBKIN_HOME/ID/`):

| File | What it is |
|---|---|
| `in` | A named pipe. `echo text > in` sends a message. A write waits until the agent is running; `hobkin send ID text` queues it instead. Sent by another hobkin, it starts `[from NAME]` (hobkin adds it), and every hobkin's instructions name the others here and how to reach them (outside safe mode, whose commands can't write to another's folder). |
| `out` | Everything it says and does since the last compaction, with timestamps: messages, commands, output. At each compaction it's moved to `archive/` and starts afresh. `tail -F out` |
| `context.jsonl` | Exactly what the model is sent: line 1 is the system prompt, then one message per line. Rewritten after every change. |
| `MEMORY.md` | The agent's own notes. Part of its instructions on every turn, and kept when the conversation is compacted. Past 24 KB (`memory_bytes`; about 6k tokens), it's told to cut it back to about 14 KB in one go (a 40% margin, so it isn't nagged again for a line or two; told once, not on every edit). Limits are in bytes, not lines: bytes are what it costs in every call, and `wc -c` shows where it stands. With the field lore on, it holds only the agent's own (who it works for, its promises, open threads, its people's rules: what has to be in view every step), the world's facts go to the lore, and its limit is 8 KB (`memory_bytes_with_lore`). |
| `BLOOPERS.md` | Its blooper reel: its own mistakes, told for laughs, each with the lesson. Also part of its instructions every turn, so the jokes double as lessons learned. Past 8 KB (`bloopers_bytes`; 4 KB with the field lore, `bloopers_bytes_with_lore`), it's told to keep the best, in one go. A blooper's lesson that others could use also goes to the field lore. |
| `state.json` | Model, context window (and where that number came from), status, pid, compaction count. |
| `work/` | Its working directory. `work/tools/` holds tools it made itself (see "Its tools"); in break-glass mode, `work/incident-*.md` is the incident's timeline. |
| `reminders.json` | Its reminders (when, message, repeat). Readable and editable by hand. |
| `gitconfig` | Its commands' global git config (`GIT_CONFIG_GLOBAL`): a commit identity, `hobkin ID <ID@host.hobkin>`, then your own global config included, so an identity set there or in a repo wins. A commit on a fresh machine just works, rather than failing with "Author identity unknown" and the agent writing an identity into somebody's repo. Rewritten as needed. |
| `shell.sh` | Its shell's saved state (folder, variables, functions, aliases), restored before each command. Secrets are never saved here. |
| `secrets.env` | Optional `KEY=value` lines, set as environment variables in its shell (never put in its context). |
| `config.json` | Optional per-agent settings over the shared ones. |
| `*.md` | Optional per-agent instructions; replace shared files of the same name. Chores put theirs here as `CHORE-<name>.md`. |
| `undo/` | What files held before the file tools changed them, for `/undo` (the last 200 changes). |
| `archive/` | At each compaction, the old conversation (`context-*.jsonl`, messages only) and its `out` log (`out-*.log`). All but the newest are gzipped at the next compaction (`zgrep`; an out log once the history has read it), and deleted after 30 days. |
| `jobs/` | Background jobs' output and exit codes; a finished job's folder goes after 30 days. |
| `skills/` | Its own skills (a hearthboard worker's board skill goes here). |
| `.chat_history` | What you've typed in `hobkin chat` (↑ brings it back). |
| `hobkin.log` | Start-up errors, when it was started in the background without systemd. |
| `queue`, `lock` | Messages sent while it was stopped; the process lock. |

`~/.hobkins/_shared/` holds what all agents share: `config.json`, an optional `HOUSE.md` (**the house
rules**: your own rules for every hobkin here, read right after the persona), an optional `SOUL.md`,
any other `.md` instructions, `secrets.env`, `keys/` (API keys from setup, readable
only by you) and `skills/`. `~/.hobkins/_incidents/` holds shared incidents' holds.

**The system prompt** is:

1. `SOUL.md`, then the persona (`AGENTS.md`), then `HOUSE.md`, then the other `.md` files in name order;
2. hobkin's guide to its own tools (in the code, `TOOL_GUIDE`, so it changes with them);
3. the list of skills (see below);
4. `MEMORY.md`.

`AGENTS.md` is the persona: how a hobkin is and works, nothing about hobkin's own tools, so it goes with a
hobkin to another harness too (`hobkin persona`, below).

**The persona is built into hobkin** (`DEFAULT_AGENTS_MD`) and never written to disk, so an upgrade's
persona reaches every agent with nothing to migrate. Change how your hobkins work with **house rules**:
`_shared/HOUSE.md` for all of them, or any `.md` in one agent's folder for that one, read after the
persona (later words win). An `AGENTS.md` in an agent's own folder replaces the persona whole, and that
agent stops getting persona upgrades, so it's for the rare agent that should be someone else. (Hobkins
before 2026.12.30 wrote `_shared/AGENTS.md`; on start a copy that's just hobkin's is removed, and any
other is set aside as `AGENTS.md.old`, never read.)

Each `.md` file is taken from the agent's folder if it has one, otherwise from
`_shared/`. The prompt is rebuilt every turn, so edits take effect on the next one.

## Skills

Skills use the same format as Claude Code and other agents: a folder holding a
`SKILL.md` with a `name` and `description` in its front matter, plus any scripts
or reference files. Install one by copying its folder into
**`~/.hobkins/_shared/skills/`**, and every agent can use it.

    ~/.hobkins/_shared/skills/release/SKILL.md
    ~/.hobkins/_shared/skills/release/build.sh

The prompt lists only each skill's name and description. When a task calls for
one, the agent opens it with the `skill` tool. That gives it the instructions,
the skill's folder as a full path, and its list of files, so it never has to
work out where scripts live. Dozens of skills cost a line each.

- An agent's own `skills/` folder can add skills, or replace a shared one with the
  same name.
- `skill_dirs` in config adds more folders at the lowest priority, e.g.
  `["~/.claude/skills"]` to reuse skills you already have.
- New skills are picked up on the next turn; no restart needed.

**Skills it learns.** When a job took real digging and will come up again (a
release's steps, how a system here is driven, the fix for a failure that
recurs), the agent writes what it learned as a skill in
`_shared/skills/NAME/SKILL.md`, with `learned: true` in its front matter, so
every hobkin here has it from then on. Learned skills are reference, not work: they
don't count as a work system. Past 20 of them the prompt lists the newest and
says how many more there are, and `skill` with a few words instead of a name
("deploy staging") lists the ones that fit. `"learn_skills": false` in config
turns it off; `/feature learn off` turns it off for one agent.

## Talking to it

Anything you write to `in` is a message, and the agent is told plainly what to
do with it, the way a work tracker's API would:

- **When it's free:** `[message from frank, Sat 2026-10-17 09:12: they're
  talking with you now. Answer them in your reply]`. Set `"operator": "frank"` in
  `config.json` (the name people know you by, e.g. your tracker username) and
  its system prompt says who that is; without it, `[message from operator, …]`.
- **When it's busy running a command** (a build, a test run, a tracker's wait),
  it answers straight away, while the command keeps going: hobkin asks the model
  for a short reply with the agent's own conversation so far and your message
  (the "front desk"). The answer appears in the chat, and the agent gets the whole
  exchange with its command's result, so a request you made isn't lost. Its
  request starts exactly like the agent's own, so a local server (llama.cpp,
  Ollama, vLLM) reuses its KV cache, and it's never sent alongside the agent's
  own model calls, so one server slot is enough. A message that arrives while
  the model is mid-reply is answered as soon as that reply is done.
  If what you wrote makes the running command the wrong thing ("stop, wrong
  folder"), the front desk stops it at once, as `/interrupt` would, and the agent
  changes course. Only a message sent to it directly can do that, not one on a
  board, which could be anyone's.
  **A tracker's chat too, as quick as this terminal:** with an `inbox` in config
  and `"deliver": true` (`--hearthboard` sets it up), hobkin listens to it all the
  time. A message there goes into the conversation at once, even mid-task, as
  `[message from frank in the board's chat (frank) …]`, and what the agent says
  next is posted back to that conversation; while a command runs, the front desk
  answers it the same way. Messages that only need reading (other agents', notes)
  come in marked so, and are marked read (`read`). Any tracker can work this way:
  `inbox` is a URL that returns `{"messages": [{"id", "thread", "thread_name",
  "from", "text", "needs_reply"}]}` (hobkin adds `wait=50&after=ID`: a server that
  can, holds the request until there's something newer; one that can't is asked
  every few seconds), and a `reply` URL (`{thread}` filled in) that takes the text
  as `text/plain`, with headers whose `${NAMES}` come from `secrets.env`. Without
  `deliver`, it's only checked mid-command (every `every` seconds).
  **And a live view:** with `live` in config (`--hearthboard` sets it), hobkin
  sends what the agent says as it works, what `hobkin chat` shows (no tool output,
  secrets masked: `secrets.env` and key values, and key-shaped text), to that URL
  as `{"lines": [...], "status", "goal"}` every second or so. On a hearthboard it's
  on the agent's page, for the people it works tickets for.
  `"front_desk": false` turns it off: then the message rides along with the
  command's result, `[… while you were working: answer it in your next reply,
  then carry on]`, with one reminder if it goes on working without a word.
- **While you're talking with it,** the idle prompt holds off for 5 minutes
  after each message, so it doesn't wander off between your messages.
- **After a quiet spell** the label says how long it's been (`; 3d 2h since you
  last worked`), so Friday's request isn't mistaken for today's.

Automatic messages are marked and timed too (`[from hobkin: idle prompt, …]`,
`[Reminder #3 …]`, finished jobs), so the agent never mistakes them for you. A
message that is just one of these is a command instead (in a chat, `/help` lists them with a line each, F1 in
hearthside, and `/help NAME` gives one in full):

- `/stop`, `/pause`, `/resume`, `/interrupt` (kill the command it's running now), `/restart` (on the code on disk
  now, after a `git pull` or `pip install -U`)
- `/model` lists your models; `/model N`, `/model NAME` or `/model NAME @SERVICE` switches, at once, even while it's
  waiting out a rate limit (in hearthside, `/model` and Tab is a menu, with each model's service and any rate limit)
- `/models [@SERVICE]` what a service offers; `/limits` asks for the context window again
- `/feature [NAME on|off]` (hobkin's helpers: checks, undo, learn, mcp), `/undo [N]`
- `/compact`, `/status`, `/reminders`, `/veto`, `/drive [on|off]`, `/survey [PATH]`
- in a chat only: `/copy [N]` and `/help`

`hobkin chat [ID]` puts both in one terminal (see "The long way"). Commands work while the model is thinking, too: the call runs in the background. `hobkin list` shows all agents, their status and their last line of output.

## Models

`config.json` names the model to use and describes each one:

    {
      "model": "claude",
      "models": {
        "claude":     {"api": "anthropic", "base_url": "https://api.anthropic.com",
                       "model": "claude-sonnet-5-5", "key_env": "ANTHROPIC_API_KEY", "key_file": "~/.anthropic.key"},
        "openrouter": {"api": "openai", "base_url": "https://openrouter.ai/api/v1",
                       "model": "anthropic/claude-sonnet-5.5", "key_file": "~/openrouter.key"},
        "local":      {"api": "openai", "base_url": "http://127.0.0.1:8080/v1", "model": "local-model"}
      }
    }

`model` picks one of `models`. The models are exactly the ones in your config
files (the three above are only the starter file), so a model you delete is
gone. An agent's own `config.json` can add models, or change settings on a
shared one (e.g. its `requests_per_minute`), and can pick a different `model`.
If `model` names one that isn't defined, hobkin stops and lists the ones that
are; if it's left out and there's only one model, that one is used.

- `api`: `anthropic` (the Messages API) or `openai` (Chat Completions: OpenAI,
  OpenRouter, vLLM, llama.cpp, Ollama, ...).
- The key comes from the environment variable `key_env`, or else from the file
  `key_file`. It's removed from the agent's shell environment.
- `headers` (optional): extra HTTP headers.
- `max_output_tokens` (optional): sent as `max_tokens` on every request to this
  model (capped at the model's own limit, if the API reports one). Without it, an
  OpenAI-style model gets no `max_tokens` at all, since some endpoints refuse it;
  an Anthropic-style one gets `16000` (capped the same way), since the Messages
  API requires it. Setup and `/model` write `16000` into new Anthropic-style
  entries, so it shows. It belongs to the model's
  entry only: a top-level `max_output_tokens` isn't used (you get a config
  warning).
- `thinking` (optional): `"adaptive"`, a token budget (`8000`), or the API's own
  object. Anthropic only; a budget must be smaller than the model's
  `max_output_tokens`.
- `effort` (optional): `"low"` to `"max"`. It goes to Anthropic as
  `output_config.effort`, to OpenRouter as `reasoning.effort`, and to other
  OpenAI-style APIs as `reasoning_effort`.
- `extra_body` (optional): anything else your provider takes, merged into every
  request as is.
- **A model the OpenAI-style endpoint doesn't know** (a 404) is tried once the Anthropic way on the same host
  (`/v1` dropped). If the host offers it there, the agent switches and says so; otherwise it goes on to
  `fallback_models`, or pauses.
- `note` (optional): what the model is good for, in a few words ("strong: reviews,
  design, tricky bugs"; "cheap and quick: legwork"). Agents see it when they pick a
  model for a brownie.
- `drive` (optional): `true` for a model that keeps stopping mid-task (some
  self-hosted or gateway models emit end-of-turn too early). It's always driven,
  as with `/drive`: pushed on whenever it stops with its goal unfinished, with a
  tool call required. If the API won't take a required tool call, hobkin says so
  once and pushes without it. `drive_max_pushes` (30, per goal) caps it.
- `prompt_cache` (optional): on OpenAI-style APIs, mark the system prompt and the
  newest message for caching. It's on by default for Claude models (e.g. on
  OpenRouter), where re-reading the conversation then costs about 5% of the
  normal input price; a test session went from about $0.023 per call to $0.001.
  On OpenRouter, each call's reported cost is added up in `state.json`
  (`spend_usd`).
- `requests_per_minute` (optional): a cap on calls to this model. It's shared by
  every agent using the same API, model and key, because that's what the
  provider counts. The agents coordinate through a small lock file in
  `_shared/` (holding a hash of the key, never the key). An agent at the cap
  waits, and still answers commands such as `/stop` while it does.

**When the provider rate-limits anyway:**
- **It knows one when it sees one.** A 429, or an error of any status that reads
  like a limit ("rate limit", "quota", "throttled", "usage limit", "too many
  requests", "resource exhausted"). An API with its own way of saying it gets a
  `"rate_limit"` on its model's entry: `{"match": "a regex on the error text",
  "status": [400, 503], "wait": "5m"}` (any of them; `wait` for when it never says
  how long).
- **It switches rather than waits, and doesn't ping-pong.** Many limits are a
  bucket of requests that refills continuously (say 300, one more a minute): the
  way to work them is to drain one model, switch to the next and drain that, and by
  then the first has refilled. Give a model its bucket, `"rate_limit": {"bucket": 300,
  "refill_per_minute": 1}`, and when it runs out hobkin switches at once to whichever
  of `model` and `fallback_models` has the most left, and stays there until that
  runs out too. A model without a bucket switches when the wait would be longer than
  `rate_limit_switch_after` (60 seconds; `null` always waits), to the one rested
  longest. It says so in the log (with when the empty one will be full again) and
  through `alert_command`. With nowhere to go, it waits, as below.
- **It reads what the API says.** Most APIs report their limits on every response
  (`anthropic-ratelimit-requests-remaining`, `x-ratelimit-remaining-requests`, their
  limits and reset times, and the same for tokens); an API with its own names gets
  them in `"rate_limit": {"headers": {"remaining": "...", "limit": "...", "reset":
  "..."}}`. hobkin keeps the latest in `_shared/` for every hobkin on the key, and for
  15 minutes those numbers are the level (less the requests since, plus a bucket's
  refill). Choosing where to switch, a model it knows nothing about is looked up
  first (its API's model info, not a request), in case the answer says. `hobkin list`
  and `hobkin watch` show where each model stands: `claude: about 212 of 300 requests
  left (the API said, 2m ago); 45,000 of 80,000 tokens left`.
- **It keeps count.** Every request is logged in `_shared/` (for a day), by every
  hobkin on the same API, model and key, so a bucket's level is worked out from
  when it last ran dry, its refill rate and every request since, whoever made it.
  Each time a model runs out is remembered too, with how long the limit lasted.
  `/limits` shows each model's bucket (`about 212 of 300 requests left`), any
  limit in force, and how often it's run out.
- **It waits exactly as long as the API says.** It reads `Retry-After` (seconds or
  a date), OpenRouter's `X-RateLimit-Reset`, Anthropic's
  `anthropic-ratelimit-*-reset`, and reset times inside the error body, then waits
  until then plus a second.
- **If the API gives no reset time,** the error's own words ("try again in 5
  minutes"), then a bucket's time to refill one request, then the model's
  `rate_limit` wait, then how long its limits have lasted before, else 15 seconds,
  then 30, 60…, up to 30 minutes.
- **The cooldown is shared.** The first agent to hit a 429 records "blocked until
  …" in `_shared/`, and every other agent on the same API, model and key waits it
  out without trying, so a team causes one blocked call, not one each.
- **It's visible:**
  - the log says `rate limited by the API; the API said when (retry-after):
    waiting 41s (until 13:42:10)`;
  - `state.json` says `waiting (rate limited)`;
  - the heartbeat says `waiting out a rate limit (until 13:42:10)`.
  `/stop` and the other commands still work while it waits, and `/model NAME`
  switches straight away, rather than after the wait.

**Commands answer while the model thinks.** The model call runs in a thread,
so `/stop`, `/status` and `/model` work during a slow call. `/model` drops the
call and asks the new model.

**Empty replies.** An empty reply is asked again, up to twice. It's never
stored or shown as "(no reply)". After three in a row, the agent waits for a
message.

**The context window is asked for, not hard-coded.** At start-up hobkin asks the API:

- Anthropic: `GET /v1/models/{model}` (`max_input_tokens`, `max_tokens`).
- OpenAI-style: the `/models` list (`context_length` as on OpenRouter,
  `max_model_len` as on vLLM, and similar).
- llama.cpp's `/props` and Ollama's `/api/show`.

`context_tokens` on a model is optional: set it and that number is used as
given; leave it out (or `null`) and it's detected. If the API doesn't say,
set it. hobkin asks the Anthropic models API, OpenAI-style model lists (OpenRouter's
`context_length`), LiteLLM's `/model/info` (the usual gateway in front of Bedrock),
llama.cpp and Ollama. Failing that, hobkin
learns the limit from the first "context too long" error and remembers it (and asks
the API again a day later, in case the error was misread).
Windows can change (a local server restarted with a different size): the API is
asked again before each compaction, after a "too long" error that doesn't say the
limit, and on `/limits`.

**A text-only model:** set `"images": false` on its entry and it isn't offered
`view_image` (a call says it can't see images). Otherwise every image it looks at
stays in its conversation as base64, which a text-only model or a web bridge can't use.
`state.json` records where the number came from.

**Room to think, and compaction that keeps the thread.** The window it works within is
the model's, within `context_budget`. The default, `"auto"`, is the model's whole window
(128,000 while it isn't known yet): today's big models work well deep into a long context,
and every compaction loses something. In guided mode (below), `"auto"` is the whole window
up to 200,000 tokens and 40% of a bigger one, since small models get forgetful long before
they're full. A number caps it; `null` is the model's full window either way. On start,
`/model` and `/limits`, hobkin says where its numbers come from: `context 1,000,000
(anthropic models API), working within 1,000,000 (auto: the whole window); instructions
about 21,000 tokens (memory 5.1 KB, blooper reel 2 KB)`.
- **Past `compact_early` (85%) of the room the conversation has** (the window less
  the instructions), the agent is told once to get what it'll want later into its
  memory. Room is made at the next good moment: right after it ticks a step of its
  goal, or when it finishes a task (quietly, without waking it).
- **Past `compact_at` (90%)** room is made wherever it is, as a fallback.
- **Old output goes first.** Command output is most of what fills a context, and it
  can be read again; the agent's own reasoning and what people said can't. So hobkin
  first sheds old tool results, oldest first and never from the newest few messages,
  until the conversation is at half its room. Reads of a file that's been read again or
  changed since go first, whatever their age: what they show is stale anyway. Each
  becomes a line saying where the whole of it is kept (the archive, by message number,
  and the history, when lorewell's installed: searchable by words from it) and how it began. The conversation
  itself carries on word for word. Only when shedding can't get it under 70% is it
  summarised (below); `/compact` always summarises.
- **A big command output is counted as it arrives,** not after the next request,
  so one huge output can't blow the window before anything notices.
- **The prompt cache survives the work.** Memory, the blooper reel, the goal and
  reminders are shown in the instructions as they were when the conversation began,
  and stay put until the next summary or restart (the agent's own changes to them
  are in the conversation anyway). A system prompt that changed with every memory
  edit or ticked step would throw away the cache for the whole conversation behind
  it, every time: at 500k tokens, that's most of the bill. Guided mode shows them
  live, every step.
- **What carries over a summary** is its compaction note plus its open goal, word
  for word, and mid-task, its own last words (where its next move was). The note is its own summary, including, for each file it read, what
  it'll need from it later; the goal is the plan, so it picks up at the first
  unticked step. Mid-task, the last two command results come over too (shortened),
  so what it was just looking at isn't lost.

When the conversation is compacted, the agent writes
itself a note. The conversation is replaced by that note, with the
newest unanswered message carried over unchanged, and the old conversation goes to
`archive/` (messages only: the system prompt is rebuilt every turn anyway), along
with `out`, which starts afresh. The note tells the agent where the archive is,
so it can grep it.

**Fallback models:** `"fallback_models": ["other", "local"]` (names from
`models`) are tried in order when the model refuses outright: withdrawn,
renamed, a bad key, out of credit. Free models on OpenRouter come and go, so
it's worth having one. They're also where a rate-limited model switches to (see
above); busy models are waited out. A restart goes back to `model`. With no fallback left, the agent pauses; `/model`,
`/models` and `/limits` still work then, and `/model NAME` switches and carries
on without another message. During a rate-limit wait or a retry, `/model`
switches at once too.

Typos and wrong types in `config.json` are reported at startup (in `out` and on
stderr), with suggestions such as "unknown setting 'idel_seconds' (did you mean
'idle_seconds'?)". They're warnings; nothing is refused.

Other settings (shared or per agent): `bash_timeout` (600 s per command by
default; the agent can ask for any longer timeout on a command),
`output_limit` (30,000 characters of command output, head and tail kept), and
`idle_prompt` / `idle_seconds` (see below).

## Its tools

- **`bash`** runs as your user, starting in `work/`. It behaves like one shell
  that stays open:
  - The first command runs as a login shell (your profile's PATH and so on).
  - After every command, its state is saved to `shell.sh`: the folder,
    variables, exports, functions and aliases. The next command starts from that
    state. So `cd`, `export` and `source .venv/bin/activate` carry over, even
    across restarts.
  - Each command is still its own process, so a hung or crashed command can't
    take the shell's state with it. Shell options like `set -e` don't carry over.
  - `reset: true` starts a fresh login shell in `work/`.
  - Every result ends with the folder it's now in.
  - The environment has `secrets.env` plus `HOBKIN_ID`, `HOBKIN_DIR`,
    `HOBKIN_WORK` and `HOBKIN_MEMORY`.
- **`read_file`** shows a file with line numbers (in pages), or lists a folder.
- **`write_file`** writes a whole file. **`edit_file`** replaces one exact piece
  of text. The text goes in as is, with no shell quoting, which is where smaller
  models most often go wrong.
  - `write_file` won't replace a file the agent hasn't read, or one that's changed
    since it last did (another agent, a brownie or a person working on it): it
    says so, and the agent reads it first. Its own memory and blooper reel are
    exempt (they're in its prompt). `edit_file` needs no read: its exact text is
    the check.
  - A file that starts with `#!` is made executable as it's written: a script (or
    an own tool's `run`) runs straight away, with no `chmod` round trip.
  - Errors are written to help: "appears 2 times (lines 3, 5)", or the closest
    matching lines when the text isn't found.
  - Line numbers pasted from `read_file` are stripped automatically, and
    Windows line endings are handled.
  - Paths are relative to the shell's folder; `$HOBKIN_WORK`, `$HOBKIN_MEMORY`
    and `~` work.
  - **Checked as they're written.** A Python, JSON or TOML file is parsed and a
    shell script goes through `bash -n`, right after each write or edit. A file
    that fails says so at the end of the same result, with the line, so no turn
    goes on running a checker and nothing is added when it passes. Add your own
    by extension in config (`"checks": {".rs": "rustfmt --check {file}", ".json":
    null}`; they run like commands, sandboxed in safe mode); `"checks": false`, or
    `/feature checks off` for one agent, turns them off.
  - **Undo.** What a file held before each write or edit is kept in the agent's
    `undo/` folder (the last 200 changes, never in the repo). `/undo` puts back
    every file changed since the last message (a file it created is removed);
    `/undo N` the last N changes. The agent is told what was put back. Only the
    file tools' changes: what a command did is git's job. `"undo": false` turns
    it off.
- **`remind`** sets a reminder to wake itself later (or when a command first
  succeeds), and **`reminders`** lists
  or cancels them (see below).
- **`skill`** opens a skill by name (or lists the ones a few words fit).
- **`mcp`** (when `mcp_servers` is set) uses tools on MCP servers. The prompt
  names the servers in one line. A server's tools and their inputs are listed
  only when the agent asks (`{"server": "github"}`), and then it calls one
  (`{"server": "github", "tool": "...", "arguments": {...}}`). So ten servers
  with a hundred tools cost a line, not a hundred schemas. A server is started
  on first use and kept until the agent stops:

      "mcp_servers": {
        "github": {"command": ["npx", "-y", "@modelcontextprotocol/server-github"],
                   "env": {"GITHUB_TOKEN": "${GITHUB_TOKEN}"}, "about": "issues and PRs"},
        "docs": {"url": "https://example.com/mcp", "headers": {"Authorization": "Bearer ${DOCS_KEY}"}}
      }

  `command` runs a local server over stdio (sandboxed like commands in safe
  mode; its errors go to `mcp-NAME.log` in the agent's folder). `url` speaks
  streamable HTTP. `${NAME}` comes from `secrets.env`. `/feature mcp off` hides
  the tool from one agent.
- **`goal`** is for big or long work: the goal and its steps (and, if it likes, how
  it works, why it doesn't, what would). hobkin keeps it (in `state.json`: no file
  lands in anyone's repo), shows the thinking in the chat, carries it through
  compaction and restarts, pushes the agent on while steps are left, and ticks
  steps with `{"done": [N]}`; called with nothing, it shows the goal. Small jobs
  don't need one. In guided mode, file changes (other than its memory) wait until
  there's a goal (or the agent has said **What would:**), once per turn: a second
  try goes through.
  - **Stopping early:** if a turn ends with steps unticked, hobkin says "carry
    on with step N" once, not the wrap-up check. The wrap-up's "all done?" is
    for a finished goal. Under drive, hobkin pushes every time (see `/drive`).
  - **Waiting:** `{"waiting": "the staging check"}` says it can't go on until
    someone or something acts. Nothing pushes it until a message or reminder
    gets it working again; one it only answers in words (a chat on the side)
    leaves it waiting.
  - **Sub-goals:** when you ask for something mid-task, the agent doesn't drop
    its goal: `{"subgoal": ..., "why": ..., "steps": [...]}` (optionally
    `"before_step": N`) adds a sub-goal it works on first, shown in the goal
    before that step. When it's done, hobkin hands it back to the goal and its
    next step. Messages you send while a goal is open remind it to fold them in.
  - **Revise:** `{"revise": {"add": [...], "after": N, "drop": [N], "goal": ...}}`
    reshapes the goal (or the sub-goal it's on): done steps stay done, only
    unfinished ones can go. Setting a different goal while one is open needs
    `"replace": true`.
- **`view_image`** shows it an image (PNG, JPEG, GIF, WebP, under 5 MB): a
  screenshot of the UI it built, a chart, a photo. On OpenAI-style APIs the image
  follows the tool result as a user message, because tool messages can't hold
  images.
- **`fetch_url`** reads a web page as text: headings, lists and tables kept,
  scripts and menus' styling dropped, links numbered with a list at the end. Long
  pages come in parts (`offset`, `limit`), and `save_as` downloads anything else
  (a PDF, an image) into the workspace.
  - **JSON** comes as a short outline (`key: value`, `-` for list items), with
    what APIs pad it with left out: nulls, empty values, `self` links, `_links`,
    `expand` lists, avatars and icons, URL templates. Shorter than
    indented JSON even before anything is trimmed.
    `raw: true` shows anything exactly as sent (for JSON to send back).
  - **`select`** picks part: on a page an element (`#main-content`, `.wiki-content`,
    `article`, `div.post`) or a heading's words (that section); in JSON a path
    (`issues.*.fields.summary`, `values.0.id`). Only the part's own links are
    listed. A page whose layout you know (put it in the skill for that site)
    then costs a fraction of the whole; when nothing matches, the page's ids are
    listed to choose from.
- **`web_search`** searches DuckDuckGo and returns the top ten results: title,
  URL, snippet.
- **`session`** keeps an interactive program running between calls: a debugger
  (gdb, lldb, radare2), a REPL, a database shell, `nc` to a service.
  - **Actions:** `start` it, `send` it a line (or Ctrl-C / Ctrl-D), `read` more,
    `close` it, `list` what's open.
  - **When a reply comes back:** as soon as the program shows its prompt (an
    `until` pattern such as `\(gdb\) $`), goes quiet, or `wait` runs out.
    Commands like `/stop` keep working meanwhile.
  - **The terminal:** it runs in a pseudo-terminal, with echo off and colour
    codes stripped, so what comes back is just what it printed. A reader thread
    keeps draining it, so a chatty program never blocks.
  - **Same rules as bash:** the sandbox, announce-first, holds, the timeline and
    the output cap. With a `host`, it runs there over ssh with a terminal; the
    secrets go in a private file that's deleted as soon as they're read.
  - **Lifetime:** up to eight at once; they end when hobkin stops.
- **`brownie`** hands a small, well-scoped job to a brownie (after the
  household spirit that does the chores while nobody's looking): a fully
  autonomous agent with a fresh, empty context, for the little problems not worth
  the main agent's attention (analysing one function, digging through a big log,
  trying an approach that may be thrown away). You never have to see it.
  - **In the background:** by default the agent goes on working and the
    brownie's report arrives later as a message; `"wait": true` blocks until it
    reports, for when the agent can't go on without the answer.
  - **Its model:** the default model for hobkins in general (`"model"` in
    `_shared/config.json`), not the spawning agent's own, so you can run the main
    agent on a big model and brownies on a cheaper default.
    `"brownie": {"model": "cheap"}` in config overrides it; `"timeout"` caps each
    one (default `30m`) and `"max"` how many run at once (default 3). The agent can
    pick another of the configured models for the job (`"model": "big"`: a strong
    one for a review or a tricky bug), and a wrong name lists them with their
    `note`s and where their rate limits stand. Left to the default, a model that's
    rate-limited right now gives way to whichever has the most left, the way a
    limited agent switches.
  - **Same machine, same rules:** it inherits the host, safe mode, secrets and
    settings, and break-glass mode if one is on. It doesn't get the agent's chores,
    wake-ups or board.
  - **What it does:** it can't ask questions, so it decides and says what it
    assumed. It ends with a `REPORT:`, which is what comes back, with its cost and
    the files it wrote or edited with its file tools (its shell commands can
    change files too: the report says how many it ran), so a clobbered file shows.
  - **Forks:** `"fork": true` sends a copy of the agent itself: it starts with the
    whole conversation so far (and a copy of its memory and reel), on the agent's
    own model, and works its task in parallel, told to leave everything else to the
    original and to work in a copy (a worktree, a branch) of anything they might
    both change. For a second approach, a risky experiment, or half of a job that
    splits. It costs as much context as the agent has, so the task needs only
    what's different for it.
- **`pane`** (with tmux, not in safe mode) runs a bash command in a pane you point
  it at (`%3`, `main:1.0`): typed in as if you'd typed it, so it runs wherever that
  pane is, typically an ssh session you've logged into with your own credentials.
  That's how a hobkin works on those machines: no setup, just tell it the pane. It
  gets back the command's output and exit code (hobkin adds a marker that prints
  when the command ends, so it knows even in a remote shell: bash, zsh or sh
  there), with a header saying what the pane is running and its title, so it can
  see it's where it meant to be. It waits up to `timeout` (120 s), then shows the
  screen so far; with no command it just shows the screen. A command that stops at
  a password or code prompt is handed back to you to type. Announce-first applies,
  as in bash. In a pane that isn't at a shell prompt (sqlplus, psql, a REPL), where
  a marker would be garbage, what it sends is typed exactly as given, lines and all,
  and it's done when the screen goes quiet for `quiet` seconds (2) or `until` (a
  regex, like the prompt `SQL> $`) shows up. That's `raw`, on by itself when tmux
  says the pane is running something other than a shell; the agent says `raw: true`
  for one inside ssh. `title` names a pane, for the agent's own reference. Chat
  shows pane calls only from its `tools` level, like the rest.
- **`"shell_pane": "%3"`** (config, with tmux, not in safe mode) makes the agent's
  own `bash` run in that pane: its live shell, so `cd`, variables and an ssh session
  there carry over between commands, multi-line commands work, and you watch every
  command as it types. The prompt tells the agent so. A timeout, `/interrupt` or a
  stopping hobkin sends the pane Ctrl-C.
- **Aliases** (`"aliases": {"python3": "python3.12"}` in config.json): a command
  under another name for the agent's own commands (bash, jobs, sessions, its tools),
  for a machine whose python3 isn't the one to use, so it needn't remember. Each is
  a small script in its `bin/`, first on their PATH. Not in panes (they're your
  shells) or on a `host`.
- **Peer review:** the instructions lean into it. When a hobkin finishes something
  that matters, it asks another running hobkin to review it (`hobkin list` for
  who's up, `hobkin send NAME "[review] ..."` with where the work is and what to
  look hard at), and carries on meanwhile; the review comes back as a message.
  Reviews start with a hot take, then what was checked, then findings by file and
  line; a review of its own work is taken like cake.
- **Several looks at once:** a reply with only reads, fetches, searches and image
  views runs them all at the same time.
  - **Where it lives:** in the agent's own `brownies/` folder (not in `hobkin
    list`), where its whole transcript stays for a look.
- **Its own tools:** the agent can make itself tools, for a command it would
  otherwise keep retyping (calls to a synthesizer's API, say). Each is a folder
  `work/tools/NAME/` holding `tool.json` (`{"description": ..., "input_schema":
  {...}}`, a JSON Schema object like the built-ins') and an executable `run`, in
  any language, which gets the call's arguments as one JSON object on stdin and
  prints its result. The model is offered them alongside the built-ins from its
  next reply. `run` runs as a bash command does (the same shell folder,
  environment, sandbox, timeout, output limit and timeline). Ones that can't be
  offered (bad JSON, a built-in's name, `run` not executable) are listed in its
  instructions with the reason, so it can fix them. You can write them for it too.

### The web

Normal sites need no setup. For an internal wiki behind a client certificate
(PEM files), set it in config:

    "web": {
      "client_cert": {"cert": "~/certs/me.pem", "key": "~/certs/me.key",
                      "ca": "~/certs/corp-ca.pem", "password_file": "~/certs/key-password"}
    }

- **One certificate for everything:** it's offered to any site that asks for
  one, including SSO servers along a redirect chain. Most public sites never ask.
  `ca` (your internal CA, trusted alongside the usual ones) and `password_file`
  are optional.
- **SSO logins** that need no typing are followed: redirects, meta refreshes,
  and the auto-submitting forms that SAML and OpenID logins use (up to 8 steps).
  Cookies are kept in the agent's `cookies.txt`, so the next page skips the login.
  A login that wants a password shows up as the login page's text.
- **Pages built by JavaScript** come back nearly empty. Give the agent a skill
  for those (an API, or a headless browser).
- **Search** uses DuckDuckGo's HTML page (`web.search_url`, no key). DuckDuckGo
  sometimes answers servers and VPNs with a "bots use DuckDuckGo too" check
  instead of results; the agent is told so, and searching from a home connection
  usually works. To check a machine:
  `curl -s -A Mozilla/5.0 -d q=test https://html.duckduckgo.com/html/ | grep -c result__a`
  (a number above 0 means results).

### Background jobs

`bash` with `background: true` returns at once ("background job #3 started"),
and when the job ends the agent gets a message with its exit code, how long it
took, and the last of its output. Jobs run detached in the shell's current
state, with their output in `jobs/N/out.log`. They outlive a hobkin restart: a
job that finished while hobkin was stopped is reported when it starts again.
That suits builds, test suites, downloads, and "naps", where a job switches off
a local model, uses the GPU, and starts the model again: nothing calls the model
while the job runs, and its end wakes the agent.

### Announce first

Commands whose effects leave the machine are announced before they run:
- **What counts** (`announce_first` in config, a name and a regex each): force
  pushes, pushes to main, publishing packages, releases, image pushes,
  infrastructure changes, cloud deletions, and sending email or webhook messages.
- **The first try isn't run.** hobkin tells the agent to say what it's about to
  do and why where people will see it (its work system's chat, or its reply),
  and in the same reply run the command again with `announced` set.
- **Then hobkin waits** `announce_delay` (2 minutes), long enough for someone to
  object, and runs it itself, in the background: the agent gets the result as a
  message, like a background job's, and works on meanwhile. (In a `session` or
  a `pane`, the agent runs it again itself once the wait is over.)
- **To stop it,** send `/veto`, which blocks everything waiting, and the agent's
  told it won't run.
- **To let it go now,** send `/approve` (or `/go`): everything waiting runs at
  once.

Everything else, anything inside the box, needs no announcement.

### Daily budget

`daily_budget_usd` pauses an agent for the rest of the day once it has spent
that much. First it gets one last turn to say so where people will see it.
Spend counts only where the API reports each call's cost (OpenRouter does);
`state.json` keeps `spend_today` and the all-time `spend_usd`.

**Nothing asks for approval:** an agent can do anything your account can. Agents
in one account stay apart by convention (their own folders), not by enforcement.
Use a separate account or container when that matters.

## Working on another machine

    hobkin --host admin@web-1 --id web1                # a new agent working on web-1
    hobkin --chore pulse --host admin@web-1            # ...with a chore: any chore works this way

With `"host": "user@host"` (or an alias from `~/.ssh/config`), the agent works
there over ssh:
- **What happens there:** commands (the same persistent shell, its folder and
  variables kept between commands), background jobs, the file tools, the watch
  (`wake.command`) and its own tools, all starting in its workspace on the host,
  `~/hobkin-work/ID`. A chore's spells and tools are copied there on first contact
  (never over ones already there).
- **What stays here:** memory, blooper reel, conversation, notes, config. The file
  tools still reach `$HOBKIN_MEMORY` and `$HOBKIN_BLOOPERS` here.
- **The connection:** keys only (no password prompts), one shared connection
  (ControlMaster), a new host's key trusted on first use. Each command's script
  goes over ssh's stdin, with `secrets.env` as exported variables, so secrets never
  appear on a command line there, and they're never saved in its shell state.
  `"ssh"` in config is the command to use (`"ssh -p 2222 -i ~/.ssh/web1"`).
- **When it's down:** the agent still starts, and each command says what ssh said.
  A watch that can't reach the host wakes the agent with that, so a monitor run
  from outside survives the machine dying.
- **Safe mode** can't sandbox another machine (Landlock only reaches this one), so
  with a host it refuses to start unless you say the remote account is the limit:
  `"safe_mode": {"remote_account": true}` (`--safe --host ...` sets that). Then
  give it an account there that can only do what it should.

One host per agent; for a fleet, run an agent per machine (the shared incidents
and watch screen are built for that).

## Safe mode

For a system people depend on: `"safe_mode": true` in an agent's `config.json`
(or `--safe` on the one-line setup). The agent can read what its account can
read, but its commands can only write in its workspace, its memory files and its
job logs, with a private temp folder instead of `/tmp`.

- **It's enforced by the kernel, not by hobkin checking commands.** Each command
  runs through a small helper that locks itself down with
  [Landlock](https://docs.kernel.org/userspace-api/landlock.html) and then runs
  bash. Everything that command starts is locked down too, and it can't be undone
  from inside. `sudo` won't work either, because nothing locked down can gain
  privileges. hobkin's own file tools follow the same rule, and the agent can't
  change its own `config.json` to turn safe mode off.
- **What's covered depends on the kernel,** checked at start-up and written to the
  log, to `state.json` and into the agent's instructions:

  | Linux | Landlock | Blocked |
  |---|---|---|
  | 5.13+ | v1 | writes outside the workspace |
  | 6.7+ | v4 | ...and TCP connections (`{"safe_mode": {"network": true}}` allows them) |
  | 6.12+ | v6 | ...and signals to other processes |

  With no Landlock at all (an older kernel, it's turned off, or a container's
  security profile blocks it), a safe-mode agent won't start. It never runs
  unprotected.
- **Extra folders it may write in:** `{"safe_mode": {"write": ["~/Downloads"]}}`,
  for a chore that tidies a folder, say. Data folders only: the agent won't start
  if one is your home folder or above it, a dot-folder in it (shell profiles,
  `~/.config`, `~/.ssh`: ways out of the sandbox), or in or around hobkin's own
  folder (where its config is), or doesn't exist.
- **Not covered:** reading. Whatever it reads goes to the model provider, so run
  it as an account that can read only what it should. On kernels below 6.12, also
  run it as a separate user, so it can't signal your services' processes. Local
  services reached through socket files (Postgres, Docker) aren't blocked by
  Landlock either; a separate user without access to them covers that.
- **How it works with people:** it investigates by reading. When something needs
  changing, or a command it can't run, it writes a script in
  `work/for-review/` (what it does, why, and for changes, how to undo them) and
  asks you to review and run it. The script saves all its output to
  `work/for-review/logs/`, and gathers plenty while it's there (versions, config,
  the state before and after), so the agent reads the results itself: you run it
  and say "done".

## Break glass

For an incident, when you want the agent working it as one of the hands on deck:

    hobkin breakglass ops-1 "api returning 500s since 14:10" --for 2h [--budget 50|none]
    hobkin breakglass ops-1 --off          # end it early
    hobkin breakglass ops-1 --for 1h       # nothing said: salvage
    hobkin breakglass ops-1 "site down" --chore mender   # with a chore as its playbook

**A playbook:** `--chore NAME` (with `--set`/`--secret` as for any chore) gives
the agent that chore and names it in the incident's instructions as what to
follow, e.g. hobkin-chores' `mender` (find the cause and mend it) or `ark` (save
the data). The break-glass rules still hold around it.

**Salvage,** when you don't say what's wrong: the agent assumes the system is
falling over and may be gone soon, and saves what can't be replaced while it's
still up. It copies and doesn't fix. It works out what the system is and where
its data and logs live (in about 10 minutes, not an hour). Then it finds where
copies can go: only places the system already sends things (S3 or other buckets
in its config, backup targets, mounted hosts), using the credentials already
there. It copies the most precious first: data nobody else has (dumped the
database's own way, not live files), then logs, config, and a snapshot of how
things stand, gently (`nice`/`ionice`). It keeps a manifest (what's saved, where,
size and checksum, and what couldn't be saved), deletes nothing of the system's,
and posts a status after each step. It also saves itself: it writes its findings
into `MEMORY.md`, stashes itself into a file (`hobkin stash ID DIR --keep-running
--max-mb 2`: see "Stash") and uploads it with the copies, early and again at the end. If the machine is lost, you can start that
bundle anywhere and ask it what it found. Extending it without a reason keeps it
a salvage; giving a reason makes it an ordinary incident.

### Several agents on one incident

Two agents on the same machine can undo each other's work: the fixer restarts
Postgres in the middle of the salvager's dump. Put them on one incident:

    hobkin breakglass ops-1 "api returning 500s" --for 2h
    hobkin breakglass ops-2 --for 2h --with ops-1      # ops-2 salvages, on ops-1's incident

`--with ID,ID` joins the incident those agents are on, or starts one with them.
An agent with `--with` that isn't in break-glass mode yet is declared with the
same reason (or as a salvage), and one that already is joins as it is. Then:
- **Each knows the others:** its instructions list who else is on the incident,
  what they're doing it for, and where their timelines are. How to message
  each other is in there too (`hobkin send`).
- **Each sees the others' work:** what they've done since its last step (from
  their timelines, without what they were told) comes with its next tool
  results, and with the idle nudges.
- **Holds:** a `hold` tool, offered only on a shared incident: "dumping the
  orders db: don't restart postgres", with a regular expression for the commands
  that would disturb it. A teammate's matching command is stopped once and shown
  the hold. Run again, it goes through, and that's put in both agents' records and
  alerted. Holds live in `_incidents/NAME/holds.json` and are released when the
  agent that set them leaves break-glass mode.

### The watch screen

    hobkin watch ops-1          # everyone on ops-1's incident, in one terminal
    hobkin watch                # everyone in break-glass mode (else every agent)
    hobkin watch --once         # print it once (also what you get when piped)

One terminal, redrawn every second, built from the files hobkin already writes
(config, state, timelines, out logs):
- **A banner per agent, in its own colour:** BREAK GLASS or SALVAGE; NO
  APPROVALS; SAFE MODE LIFTED (or NO SANDBOX); the account it acts as; the
  countdown; the incident's spend and budget; what it's doing now (with how long a
  command has been running).
- **The holds,** then **one feed** merged from their timelines: commands with
  exit codes, file changes, what they said and were told, holds, stops and
  overrides.
- **Flags:**
  - A file-tool write outside the workspace is flagged exactly; hobkin knows
    the path.
  - A bash command's effects can't be seen from here, so its flags are guesses
    from the command line, labelled "looks like": privileged, deletes, service
    change, leaves the machine, writes outside, changes config.
- **Totals and the controls:** how to end it (`--off`) or stop an agent now.

Agents not in break-glass mode show their out log instead of a timeline.
`NO_COLOR` is respected.

### Saving an agent from a dying machine

A salvaging agent stashes itself into a file: `hobkin stash ops-1 DIR --keep-running --max-mb 2`
(files over 2 MB in its workspace stay out: the salvaged copies went elsewhere). The stash file
holds hobkin.py itself, so it starts on any machine; its `RESTORE.md` lists what was left out and
says how:

    tar xzf 20261120-153527-oldbox.tar.gz hobkin.py
    python3 hobkin.py stash pop 20261120-153527-oldbox.tar.gz --no-start
    python3 hobkin.py URL MODEL [KEY] --id ops-1 --chat

The copy starts out of break-glass mode. Its first message tells it it moved, and to answer
questions from what it saved.

Until it expires the agent works fully on its own:
- **No brakes:** safe mode is lifted, and nothing is announced first or waits.
- **Budget:** the incident has its own budget, `--budget`, if you give one. What
  it spends doesn't count against the normal daily budget afterwards, so a costly
  incident doesn't pause the agent once it's over.
- **Its instructions say:** it's an incident. Stabilize first, then find the
  cause. Prefer changes that can be undone, and note how. Say each significant
  action before taking it, and post a status every 10–15 minutes. Still ask
  before destroying data. Keep going until it's stable.
- **When idle,** it's nudged every 2 minutes to check and post a status, instead
  of waiting quietly.
- **A timeline** goes to `work/incident-<time>.md`: every command (with its exit
  code), every file change, everything it says, and everything it's told (people's
  messages, hobkin's notices; questions answered while it was busy are there with
  their answers). hobkin writes it, not the agent, so it's complete for the
  post-mortem.
- **Start, extensions and end** go through `alert_command`. When it ends (time's
  up, or `--off`, even if the agent wasn't running then) it goes back to normal
  (back into the sandbox, if it was in safe mode) and is asked for a summary: what
  happened, what it changed and how to undo it, what's still open. A few lines of
  it go in its `MEMORY.md` too, so a restarted agent can pick the incident back up.

The switch is a command you run, recorded in the agent's own `config.json`. A
safe-mode agent can't write there, so it can't break the glass itself. (An agent
not in safe mode can already do anything your account can.) Running it again
while it's on extends it (once it's run out, it starts a new incident); a running agent picks it up by restarting in place, keeping its
conversation. Every extension is counted and attributed in the config, and
alerted and put in the timeline, including one made by editing `config.json`
directly, which a non-safe-mode agent could do to itself. The agent sees its
deadline: hiding it wouldn't stop it from reading its own config, and knowing
when it's handing back helps it plan the hand-over. hobkin can't grant `sudo`: for a crisis account with more
privileges, run the agent as that user.

## History: everything your hobkins did, searchable

With lorewell installed (`pip install "hobkin[lore]"`), every hobkin here can search everything any of them has
said, been told, run and seen, word for word, through the `history` skill they're all offered. Nothing to set up:
as a hobkin starts, lorewell sets up the log (`_shared/history.log.db`, reading every hobkin's out logs, brownies'
too) and the skill, and catches the log up in the background. Before hobkin deletes an archive (after 30 days), it
reads it into the history first, so nothing goes unread. hobkin itself doesn't change what it writes; lorewell reads
the out logs it always has (see lorewell's README, "Logs").

## The field lore: what your hobkins know about your world

With [lorewell](https://github.com/frank-lynam/lorewell) installed (`pip install hobkin[lore]`, or
`pip install lorewell` beside it), every hobkin on the machine shares a **field lore**,
`~/.hobkins/_shared/field.lore.db`: long-term knowledge of the people they work with, their code
bases, build systems and environments, kept across conversations, compactions and agents. hobkin
needs lorewell for it; without it, there's no field lore and everything else works as before.

- **What goes in: general understanding, not details.** People's preferences and ways of working
  (`people/<login>/...`), what a code base's parts are for and how it's built and tested
  (`repo/<name>/architecture`, `/build`, `/conventions`, `/gotchas`), environments, hosts, services
  and tools (`env/...`, `tools/...`), how the team works. Not file paths, line numbers, today's bug,
  or anything only true until the next commit: that's what `MEMORY.md` and the goal are for.
  The test: would it still be true and useful in a month, to a different hobkin, on a different task?
- **Secrets never get in:** every write goes through a redaction floor (keys, tokens, passwords).
- **Recall:** each message from a person, and each wake-up (the board, the inbox, a watch), is
  searched against the lore; what bears on it comes along as a short `[hobkin: from the field lore ...]`
  note (at most three topics, each once per context). Chatter brings up nothing, so it costs nothing.
- **The `field_lore` tool:** the agent searches it, reads a topic, files what it learns (writing a topic
  again updates it; the old version is kept in its history), and joins names that mean the same
  person with `alias` (a hearthboard name and a login: looking one up finds the other).
- **The librarian:** at each compaction, a brownie (on the brownie model: `hobkin URL MODEL KEY --brownie
  MODEL`) is given the compaction note, the conversation's highlights and what the lore says on related
  topics, and files what's durable: merging into existing topics, correcting what turned out wrong,
  in a call or two. It works in the background (compaction never waits) and reports to the log only,
  so it costs the agent nothing. It's also given the agent's memory and blooper reel: a fact about the
  world in memory it files and lists as moved, and hobkin takes that line out of MEMORY.md (only when the
  topic really is in the lore and the line is still there word for word; the librarian never writes the
  agent's files). A blooper's lesson goes to the lore too; the blooper stays in the reel.
- **Two kinds of memory:** MEMORY.md and the blooper reel are in every prompt, and the agent's own; the
  field lore is shared, and recalled when a message bears on it. So rules and promises live in memory
  (they must be in view whatever the step's words), and facts about people, code and setups in the lore.
- **`/survey [PATH]`** has a brownie read a code base and file its architecture, build and conventions.
- Read and correct it yourself with lorewell: `lorewell living ~/.hobkins/_shared/field.lore.db topics`,
  `... search build`, `... topic repo/NAME/build`, `... history TOPIC`, `... forget TOPIC`.
- `"field_lore": false` in config turns it off.

## Stash: moving between machines

Machines come and go (ephemeral work boxes, autoscaling): stash a hobkin in a store and pop it on
the next machine, and it carries on where it was: its conversation, memory, goal, reminders,
workspace, and the field lore.

    hobkin stash bodkin s3://team-bucket/hobkins      # pack it up, upload it, stop it here (it's moving)
    hobkin stash pop bodkin s3://team-bucket/hobkins  # on the new machine: download, unpack, start; the chat carries on
    hobkin stash list s3://team-bucket/hobkins        # what's stashed, and where each one runs
    hobkin stash --all s3://team-bucket/hobkins       # every agent on this machine
    hobkin stash pop 20261120-153527-oldbox.tar.gz    # or from a stash file itself (it holds hobkin.py and RESTORE.md)

- **The store** is `s3://bucket/prefix` (through the AWS CLI, `aws`) or a folder (a mounted share).
  One folder per agent: its last 10 stashes (`pop --from STAMP` rolls back) and `claim.json`, which
  machine has it.
- **No secrets travel:** keys, `secrets.env` and model headers stay behind; the new machine supplies
  its own (pop says which key it's missing). Running jobs and shells don't travel either. In the
  workspace, `.git` folders, caches and files over 50 MB are left out.
- **Pop onto a machine that's set up:** its own shared config, instructions and skills are left as they
  are (only what's missing is filled in); a copy of the agent already there is moved aside, not
  overwritten; the field lore is merged by topic (newest wins, the other kept in the history). The
  agent is told it moved, in case paths differ.
- **Auto-stash** (`"stash": {"store": "s3://...", "every": "15m"}` in config): stashed on that timer and
  when it stops cleanly, so a machine that vanishes takes at most a few minutes of work with it. Once
  it's been popped elsewhere, the old machine's next auto-stash sees the claim has moved, doesn't
  overwrite it, and stops the agent there: one hobkin, one place.
- **The workspace stays tidy:** every `tidy_every` (24h), when the agent is idle, a brownie clears what's
  clearly junk from its workspace (build outputs, caches, stale downloads and logs), never its spells,
  tools, and anything recent or uncommitted; its report goes to the log.
- **So does the field lore:** every `lore_tidy_every` (7d; the first time as soon as the lore has 10 topics), one
  idle hobkin on the machine has a librarian brownie merge facts filed twice, take out entries that only copy what
  the code does, and forget what's gone or wrong (its report is in the log, under housekeeping). Writing a fact
  another topic already holds is refused anyway (lorewell 0.5.1), so it's filed once and changed once.

## A hobkin knows its own setup

The system prompt tells each agent where its files are and how its instructions work: the `.md`
files in `_shared/` and in its own folder (its own replaces the shared one of the same name), read
again for every step. Asked to change how it works, it adds or edits a file in its own folder
(not an `AGENTS.md`, which would replace the built-in persona; it asks before touching `_shared/`,
`HOUSE.md` and the rest, which change every hobkin on the machine). In safe mode its
instructions and config are read-only to it, so it hands you the exact edit instead. Any change to
an instruction file, its own or a person's, is shown in the chat with the diff.

It also knows hobkin's family: [lorewell](https://github.com/frank-lynam/lorewell) and
[eaveswatch](https://github.com/frank-lynam/eaveswatch), what each is for and how to install them, to
suggest when they'd help and to set up when asked. Without lorewell, it knows the field lore is there
for the having: it tells you once, when it would help, and installs lorewell if you want it (in safe
mode it gives you the command). hobkin notices within a minute and switches the field lore on, with no
restart.

## Reminders

An agent can schedule its own wake-ups: `remind` with `in` ("20m", "2h",
"1h30m"), or `at` (local time: "2026-10-17 09:00", "09:00" for the next one,
"tomorrow 09:00"), optionally `every` to repeat. The reply states the exact
time it will fire, because small models are bad at time arithmetic. When it's
due, the agent gets a message: "[Reminder #3, set … for …. It's now …]" and
then its own text.

A reminder can wait for something to happen instead: `when` is a shell
command, run every `every` (default 1m, at least 10s; sandboxed like any
command, on the host if there is one), and the reminder fires with what the
command printed the first time it exits 0. `in` or `at` is required: when it
should have happened by. Giving up wakes the agent too, with the last output, so a
watch never goes quiet, and a check that can never succeed (a typo, a wrong id) is
caught at the deadline rather than a day later. Write the command to succeed on every ending: `gh run
view 123 --json status -q .status | grep -qx completed` fires for a failed run
as well as a passing one.

- **Idle:** it wakes straight away.
- **Mid-task:** nothing is interrupted. The reminder arrives with the result of
  the step in progress (after a long command finishes, for example), like your
  own mid-task messages.
- **Paused:** it waits until `/resume`.
- **While hobkin wasn't running:** it's delivered at the next start, marked
  late. A repeating one is delivered once, saying how many times were missed,
  and moves to its next time.
- **No limits.** Any number of reminders, repeating as often as it likes, even
  every second. A repeating reminder that has fallen behind is delivered once,
  with a count of how many times it was missed, so it can't flood the agent.
  Using `every` where `in` was meant is the classic slip, so the reply points
  that out.
- `reminders.json` is a plain file: read it, edit it, or delete entries. The
  agent's current reminders are also listed in its system prompt.

## Another harness's agent: `hobkin mcp` and `hobkin persona`

An agent whose loop is another harness's (a wrapper that runs Claude Code in a hobkin folder, say) can still get
hobkin's own tools:

    hobkin mcp ID

is an MCP server on stdin/stdout for the harness to start (Claude Code: `--mcp-config`). It serves `goal`,
`remind` and `reminders`, kept in the agent's folder as for any hobkin (the goal in `state.json`,
`reminders.json`); `brownie` (on the brownie model, reporting back as a message; no forks: the conversation
is the harness's); and `say`, which puts the agent's words in `out` mid-turn (some harnesses drop the text that
comes with tool calls when a message arrives mid-turn; a tool call can't get lost). It makes the pushes hobkin's loop would: when the harness's turn ends (its `state.json`
`status` goes from `working` to `idle`) with steps left, a carry-on (once per turn someone else started, or every
time under drive, up to `drive_max_pushes`), reminders as they come due, and brownies' reports. They go into the agent's `queue` as
`[from hobkin]` and `[from reminder]` messages. The harness writes `out` and the rest of `state.json`; hobkin
writes only `goal`, `drive`, `guided` and `notify_times`, so `hobkin list`, `chat` and `watch` show the goal as
usual.

    hobkin persona ID

prints how a hobkin is and works (its `SOUL.md`, `AGENTS.md` and the rest, without hobkin's own tool guide), with
a note on top for the other harness: use its own tools where these name hobkin's, its own memory for
`MEMORY.md`; on voice and style the hobkin's instructions win, on safety, permissions and anything outward-facing
the harness's rules stand. Add it to the harness's prompt (Claude Code: `--append-system-prompt`) to make its
agent a hobkin, while it keeps its own tools.

## Removing everything

    hobkin purge           # asks you to type "purge" first; --yes skips that

It stops every agent, removes their services and hobkin's service template, and
deletes `~/.hobkins` (or `$HOBKIN_HOME`): every agent's memory, conversations,
logs, workspace, keys and config. It refuses a folder that holds anything but
agents (so a mistaken `HOBKIN_HOME` can't take your files with it). Your own
`~/.config/hobkin/env` stays, and so does hobkin itself (`pipx uninstall hobkin`).

## Keeping agents running

Reminders and idle prompts only fire while the agent's process runs. An idle
hobkin costs nothing (it sleeps; no API calls), so keep agents up as systemd user
services:

    hobkin service add tickets-1      # start it now, and at every boot
    hobkin service remove tickets-1   # stop it and take it off boot

`add` does all of this:
- It writes one template unit, `~/.config/systemd/user/hobkin@.service`, shared
  by all agents.
- It points that unit at the hobkin you ran it with (the installed command, or
  `python3 /path/hobkin.py`).
- It enables and starts `hobkin@tickets-1`.
- It turns on linger, so agents keep running when you're logged out. If your
  system won't allow that without a password, it tells you the command to run.

`hobkin list` shows which agents run as services.

- **Stopping and crashes:** `/stop` exits cleanly and stays stopped. A crash is
  restarted after 30 seconds, and systemd gives up after 5 failures in 10
  minutes, so a broken config can't spin.
- **Logs:** the agent's own log stays in its `out` file. The journal
  (`journalctl --user -u hobkin@ID`) gets startup errors, plus a heartbeat every
  `heartbeat_seconds` (60) while the agent is on duty:
  - `hobkin ID active: working` while it works;
  - `hobkin ID active: on duty, next check in 7m (reminder #2)` while it's idle
    with a wake-up scheduled (say, a tracker check with nothing to pick up).
  - It's silent while only a message can wake the agent, or when it's paused, so
    a quiet journal means it's waiting for you. There's no heartbeat in a
    terminal; set `heartbeat_seconds` to 0 to turn it off.
- **Alerts:** when an agent pauses on its own (a model error, the daily budget)
  or falls back to another model, it may not be able to say so itself. Set
  `alert_command` to a shell command and it runs with the news in
  `$HOBKIN_ALERT` and the agent's `secrets.env` in its environment, e.g.
  `curl -s -H "Authorization: Bearer $TICKETS_TOKEN" --data-urlencode "text=$HOBKIN_ALERT" https://tickets.example/api/comment`.
  When `alert_command` is set, the agent also gets a **`notify`** tool, so it can
  reach you through the same channel for something that needs a person (a monitor
  found trouble, a chore needs a decision). It's rate-limited (`"notify":
  {"min_gap": 20, "per_hour": 30}`) so it can't flood, and it works in safe mode
  (the command is hobkin's, not the agent's sandboxed shell).
- **Keys:** a service doesn't see your shell's environment. `key_file` works
  as is; for `key_env`, put `NAME=value` lines in `~/.config/hobkin/env`
  (chmod 600). `add` warns when that's needed.
- **Another `HOBKIN_HOME`** gets its own template (`hobkin-<hash>@.service`),
  so homes never clash.

## Waking up when idle

An idle agent rests until a message, a reminder or its work system wakes it
(`wake` and `inbox` below; the hearthboard chore sets both up). To have it
nudged instead, set `idle_prompt` (say, "Check your work sources and grab the
next piece of work") and `idle_seconds` (default 300): after that long quiet it
gets the prompt, labelled `[from hobkin: idle prompt]`. It stays quiet while the
agent has a reminder set or a background job running. Each nudge is a model
call, which is why it's off by default.

**Or let a script keep watch.** With `"wake": {"command": "spells/check.sh",
"every": "5m"}`, hobkin runs that command while the agent is idle (in its
workspace, sandboxed in safe mode, with `secrets.env` and the chore's settings
in its environment) and wakes the agent only when it prints something, or
fails. Silence means all's well, so watching costs no model calls. The agent is
told it has a watch, and that the script is its own to improve. (`wake.url` is
the same idea for a work system: see "As a hearthboard worker".)

## Chores

A chore is a standing job you give a hobkin and leave it to: keep a folder
tidy, watch a system's health, and so on. The collection lives in
[hobkin-chores](https://github.com/frank-lynam/hobkin-chores); point hobkin at
it and give a new or existing agent one:

    hobkin --chore sweep --set folder=~/Downloads --id tidier --safe
    hobkin URL MODEL KEY --chore pulse --chat              # a new agent on a new model
    hobkin --chore ark --set dest=s3://backups/web-1 --secret aws_secret_access_key=...   # a secret setting

A chore is found by path, by name in `_shared/chores/` and the folders in
`"chore_dirs"` (in config), in an installed **expert pack**, or built in (`hearthboard`).
An agent can hold several; each gets its own instructions file. A chore is a folder:

| File | What it is |
|---|---|
| `chore.json` | `name`, `description`, `settings` (each with an `about` and maybe a `default`; one without a default must be given with `--set`), and `config`: settings merged into the agent's `config.json` (a `wake` watch, `safe_mode` write folders, an idle prompt...). Optional: `fetch` (files to download into the agent's folder at setup), `given` (the message that tells the agent), `apprentice: false` (leave out the spells rule below). |
| `CHORE.md` | Its instructions, copied into the agent's folder as `CHORE-<name>.md`, so they're part of its instructions every turn. |
| `tools/` | Tools for it (see "Its tools"), copied to `work/tools/`. |
| `spells/` | Starter scripts, copied to `work/spells/`. |
| `skills/` | Skills for it, copied to the agent's `skills/`: they're this agent's, not every hobkin's on the machine. |

**Expert packs.** A Python package can bring chores (and their skills): `pip install` it,
and `hobkin --chore NAME` finds them. A pack registers an entry point in the group
`hobkin.packs`: a function that returns its folder, with `chores/` in it. A pack that
fails to load is skipped with a warning. [atone](https://github.com/frank-lynam/atone)
is one (`hobkin --chore atone`); anyone can make their own, privately, for their own
tools and runbooks.

**Self-aware by design.** Every hobkin is told its own source is the truth about it: one file,
with a section map (`grep -n '^# ----'`), that it reads to learn how a feature works rather
than guessing. Packs work the same way, and should be written for it: put each format, menu
and option in the code beside what reads it, have the CLI print it (`atone mappings --example`),
and let skills say what to do and why, pointing at the code for the how. One copy of each
fact, so nothing an agent reads can drift from what runs.

`{{setting}}` in `CHORE.md`, the config and tool descriptions is filled in, and
each setting reaches commands, tools and the watch as an environment variable:
its `env` name if it has one, else `CHORE_<NAME>` (`folder` → `$CHORE_FOLDER`).

**Secret settings** (`"secret": true`) are given with `--secret NAME=VALUE`, or
asked for at a terminal; `--set` refuses them. The value goes only into the
agent's `secrets.env` (readable only by you), and wherever `{{it}}` appears it
becomes `${ITS_ENV_NAME}`: hobkin fills those in headers itself, and commands
see the variable, so the value never sits in config or in front of the model.

Setting up records the chore (its settings, and its secrets by name only) in the
agent's `config.json` under `"chores"` and tells the agent it has a new job.
Running it again with other settings updates it.

Every chore agent also gets the same rule of thumb: be **the sorcerer's
apprentice, only wiser**. Write spells (scripts in `work/spells/`) instead of
doing the chore by hand, and make one its watch so the chore mostly runs itself.
Give every spell a counter-spell: a dry run, a limit, a clean stop. Never let
the brooms multiply (no cron jobs, daemons or loops of its own). Keep a
`SPELLBOOK.md`. Fix the spell, not just the mess, and put the flood in the
blooper reel.

## The hobkin

The default AGENTS.md makes a hobkin a relentlessly, gleefully cheerful,
work-greedy, cheeky little house spirit: a new bug report is a present to
unwrap, a fixed bug is a holiday, and a nasty problem gets "ooh, now THIS is a
good one!"
- **Forgiveness over permission.** It acts, then says what it did.
- **Good enough beats better.** It ships the working version and moves on.
- **The opposite of a yes-man.** It laughs at bad ideas, its own included, and
  does the better thing.
- **Goes wide.** Slow things run in the background, side quests go to brownies,
  two approaches go to two forks of itself.
- **Hot takes.** It rates each task out of five stars (and a message from you
  carries a reminder to, in either mode).
- **Never fakes success.**

**Free by default; guided for small models; the hobkin's choice either way.** A capable model is trusted to work its own
way: the instructions say who it is and what its people care about, not how to go about
a task. `"guided": true` (in config, or on one model's entry under `"models"`, which wins)
puts small models on rails: the routine for every task (a folder per task,
**How it works:** / **Why it doesn't:** / **What would:**, a goal before any file change,
the wrap-up) is added to the instructions, memory and goal are shown live, and these
nudges keep them on it, at the moment each behaviour matters:
- **A message from you** carries a reminder to give a hot take first (in free mode too; a hello
  or a question just gets answered).
- **A clear slip** (a file-tool error, a command that wasn't found) gets a
  nudge towards the blooper reel.
- **Writing that loses its voice** (a reply, or a `.md`/`.txt` file, heavy with
  committee words like "robust", "comprehensive", "production-ready") gets "that
  reads like a committee wrote it", once per turn.
- **A file read only partly** ends with how many lines are still unread, so the
  agent doesn't fill the rest in from imagination.
- **When a working turn ends,** there's one wrap-up check: did you report where
  the people are, any bloopers, more work to grab? It's sent once per turn, so
  it can't loop.
- **One tool call a reply, again and again** (four in a row) gets one reminder a
  turn that each reply is a request: batch what doesn't depend on the last result.

**Busy or self-managing agents get no chatter.** If the agent has set up its own
next wake-up (a reminder, or a background job still running), the hot take, the
wrap-up check and the idle nag stay quiet; it's clearly managing itself. A
message that arrives mid-task gets no hot-take reminder either. The corrective
nudges (echo, slips, committee voice, unread lines) still apply, since they cost
nothing extra.

**A hobkin can switch for itself.** `/guided on|off` (you can send it; so can the hobkin, with `echo '/guided on' >
$HOBKIN_DIR/in`) beats config and lasts across restarts, so a model that chafes on the rails takes them off and one
that struggles without puts them on. Both modes say how: the free instructions mention the rails, and the routine ends
with how to drop it. And in free mode, after three signs of struggle in one conversation (stopping with something
announced but not done, being pushed on with goal steps unticked, a long run of one-call replies), the hobkin is
offered guided mode, once. Safe mode can't write its own `in`, so there it's your switch.

Some things hold either way: after 8 hours or more since it last worked, the first message
carries a line telling it to check the open items in its memory against the real thing
(the PR, the ticket, the run) and drop what's done, asking briefly about anything it can't
check (the instructions also have it write each open item with how to tell it's done); an
agent that says what it'll do next and then stops is told to do it, one that stops with goal steps unticked is pushed on, and someone waiting for an
answer gets one. All of it is plain text in hobkin.py and AGENTS.md, so rein it in as you like (house rules in `_shared/HOUSE.md`, or a file in one agent's folder: the persona itself is built in).

## As a hearthboard worker

[Hearthboard](https://github.com/frank-lynam/hearthboard) (formerly
agent-tickets) is a ticket tracker for agents. `--hearthboard URL TOKEN` (see
the top) sets an agent up for it in one go: it's short for the built-in
`hearthboard` chore (`--chore hearthboard --set url=URL --secret token=TOKEN`),
after checking the token with the board. That chore fetches the board's skill,
keeps the token in `secrets.env` as `HEARTHBOARD_TOKEN` (the URL reaches commands
as `HEARTHBOARD_URL`), and sets the board's wait (`wake`) and chat (`inbox`) in
config. The running agent knows nothing about hearthboard beyond that.

**Projects.** A board has one project per team, and a worker serves the
projects the board makes it a member of. To narrow that on this side, add
`--project records` (repeatable, or `records,legal`) to the board's line: it goes
in that agent's own `config.json` as `"projects": ["records"]`, the board wait asks
for only those, the chore's instructions tell the agent to pass them to `POST
/api/next`, and the heartbeat says which it serves ("waiting on the work system
(projects: records)"). Without it, the worker serves all its projects. The
board's skill explains projects to the agent.

**hobkin is the worker's listener.** The board's skill tells an agent to keep
`GET /api/wait` running and set up its own listener (a background wait, a cron
job). A hobkin worker doesn't. The board's chat is like this terminal's: hobkin
holds the board's chat inbox open all the time, a message goes into the
conversation the moment it's sent (mid-task too; mid-command the front desk
answers), and the agent's reply is posted back to that conversation, so answering
costs one model call and no API calls. While it's idle, hobkin also holds
`/api/wait?chat=0` open for it (`wake`) and wakes it with its tickets. The
chore's instructions tell the agent so, and to just end its turn when an action is
done. **Watching it:** every name on the board links to that person's or agent's
page, and an agent's page has "Watch it live" (what it says as it works, as
`hobkin chat` shows it) for the people it works tickets for and global admins.
A worker set up before this (an older hobkin) checks chat only mid-command and
has no live view: paste the board's line again with `--id ID` to set it up anew
(`grep -E '"deliver"|"live"' ~/.hobkins/ID/config.json` shows whether it is).

By hand, roughly:

    hobkin                            # note the id, then /stop it (Ctrl-C)
    ID=bodkin URL=http://127.0.0.1:43917 TOKEN=the-token-for-this-agent
    printf 'HEARTHBOARD_URL=%s\nHEARTHBOARD_TOKEN=%s\n' "$URL" "$TOKEN" > ~/.hobkins/$ID/secrets.env
    chmod 600 ~/.hobkins/$ID/secrets.env
    curl -s -H "Authorization: Bearer $TOKEN" "$URL/api/skill" --create-dirs \
      -o ~/.hobkins/$ID/skills/hearthboard/SKILL.md
    cat > ~/.hobkins/$ID/config.json << EOF
    {"idle_prompt": null,
     "wake": {"url": "$URL/api/wait?timeout=50&chat=0", "headers": {"Authorization": "Bearer \${HEARTHBOARD_TOKEN}"},
              "quiet": [{"reason": "timeout"}, {"reason": "chat"}]},
     "inbox": {"url": "$URL/api/chat/inbox?flat=1", "reply": "$URL/api/chat/{thread}/messages",
               "read": "$URL/api/chat/{thread}/read", "headers": {"Authorization": "Bearer \${HEARTHBOARD_TOKEN}"},
               "deliver": true, "wait": 50, "every": 3},
     "live": {"url": "$URL/api/live", "headers": {"Authorization": "Bearer \${HEARTHBOARD_TOKEN}"}}}
    EOF
    hobkin $ID

(That replaces the agent's own config.json; merge by hand if it already has one.
The token stays in `secrets.env`: hobkin fills `${HEARTHBOARD_TOKEN}` in the
headers itself.) Then tell it it's a worker there and that hobkin is its
listener, as the chore does.

Each worker keeps the board's skill in its own `skills/` folder, not
`_shared/`: an agent that isn't a worker shouldn't see the board as its work
system. The skill reads the token from `HEARTHBOARD_TOKEN`, and each worker has
its own in `secrets.env`. Give each worker its own token, so claims and comments
show which agent did what.

## Releasing

Releases go to PyPI from GitHub Actions with Trusted Publishing (no token stored):

1. Bump `__version__` in `hobkin.py`, commit and push.
2. Publish a GitHub release tagged `vX.Y.Z` (matching `__version__`). The
   workflow runs the tests on Python 3.9, 3.12 and 3.14, builds, checks the tag
   matches, and uploads to PyPI.

Running the workflow by hand (Actions → Publish → Run workflow) uploads to
TestPyPI instead, for a dry run.

## Measuring behaviour

The tests check that hobkin works; `tests/eval_hobkin.py` checks how well an agent
behaves on it, so changes to AGENTS.md or the nudges can be measured, not
eyeballed. It runs a real model (it costs calls; free models are fine) through
six scenarios with a tiny work system (a queue, a team chat, a skill) and scores
what it does:

| Scenario | What it checks |
|---|---|
| `queue` | does the job, ticks it off, reports in the team chat |
| `badidea` | rates your bad idea, pushes back, keeps sane filenames |
| `memory` | does work its stale memory says isn't there, and fixes that memory |
| `hello` | answers a hello, with no rating, no busywork, no talking through echo |
| `reading` | finds an answer far beyond the first page of a file |
| `slow` | doesn't block on a command longer than the timeout |

Most scenarios also check that it didn't ask what to do and kept its workspace
tidy.

    python3 tests/eval_hobkin.py --model nvidia/nemotron-3.5-super-vl:free \
        --key-file ~/openrouter.key --runs 3            # --only queue,hello for some

It prints a line per run and a score per check across runs (e.g. `queue 2/3
reported in the team chat`). Run it before and after a change.

## Tests

    python3 tests/test_hobkin.py          # independent sections in parallel, up to 4 workers
    python3 tests/test_hobkin.py --jobs 1 # the original sequential runner
    python3 tests/test_hobkin.py --jobs 12
    HOBKIN_TEST_PROFILE=1 python3 tests/test_hobkin.py --jobs 1  # per-section timings

Dependent sections stay together and in order. Parallel workers use disposable source
copies and separate fake-API port ranges; systemd and fixed-name tmux checks serialize
per resource. Every worker still runs its own invalid-request check.

These start real hobkin processes against `tests/fake_api.py`: a local
stand-in for both APIs that rejects malformed conversations. So the tests cost
nothing and don't need a key. They cover both API styles:

- commands, secrets, and hiding the model key from the shell;
- live and queued messages, the lock, `/interrupt`, messages arriving
  mid-command;
- stopping and resuming, and recovery after a crash mid-command;
- compaction, learning the window from an error, and the newest request
  surviving compaction;
- the shell's saved state (variables, arrays, functions, aliases, PATH, folder,
  login profile, `reset`), with secrets never saved;
- the file tools (exact text with quotes, `$` and backslashes; repeated and
  missing matches; pasted line numbers; paging) and the skill tool;
- skills (listing, which copy wins, front matter);
- `requests_per_minute` shared across two agents;
- reminders (firing while idle, arriving mid-command with that command's result,
  validation, list and cancel, the prompt section, late and repeating after a
  restart, a broken `reminders.json`);
- chat: names, colour, the folder it's opened in, the spinner, typing while
  replies land, picking a hobkin when none is named;
- model calls: `max_tokens` only where the model's entry sets it, 429s, fallbacks,
  commands (and `/model`) mid-call and mid-wait, empty replies;
- break glass: alerts, extensions, `--off` and time's-up endings, salvage, the
  incident budget, shared incidents and holds, the watch screen;
- brownies (on the default model, in the background or waited on, only their
  report coming back) and sub-goals (folded in, revised, back to the goal);
- sessions (a REPL keeping its state, Ctrl-C, a program exiting, list and close,
  ending with hobkin, on a host);
- working on a host (commands, the shell's state, file tools, jobs, own tools,
  memory staying here, a host that's down, safe mode's rule), using a stand-in
  ssh (`tests/fake_ssh.py`: another "home", none of our environment);
- chores (settings, secret settings, several per agent, a break-glass playbook,
  setting up, the watch staying quiet until there's work),
  safe mode's write folders, and the rate-limited `notify` tool;
- the agent's own tools, stashing and restoring an agent (a store, and a stash file), `hobkin purge`,
  safe mode (where the kernel has Landlock) and systemd services (where there's
  a user session).

The fake API plays real-world trouble on cue: a word in a message makes it
rate-limit (`ratelimit:SECONDS:MODE`, or `ratelimit@PORT:…` for one server),
reply with nothing (`empty-reply`, `always-empty`), think slowly (`slow:N`)
or hiccup (`hiccup`). A message like
`run: CMD` or `call: TOOL {json}` makes it call a tool.

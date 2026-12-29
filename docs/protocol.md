# HTTP and WebSocket protocol

All messages are JSON and carry `type` and `v` (schema version, currently `1`). The pydantic
models in `armlab/protocol.py` are the single source of truth.

The server listens on a loopback address only (`127.0.0.1` by default; other hosts are rejected
when the configuration is loaded). Default port: 8000.

## Pairing and control

The CLI obtains an expiring, single-use link. The agent binds the link to the browser's exact
loopback host and port, which may differ from the server's bound port when using SSH forwarding.
The browser removes the fragment from its address and exchanges the ticket at
`POST /api/session`. The response sets an HttpOnly, SameSite=Strict cookie and returns two
values. The cookie name includes the browser host and port so separate tunnels to the same
agent can coexist in one browser. The browser proof is scoped to the origin and tab session,
so a reload can get a fresh tab. The tab token stays in page memory. Open a new paired link
to start another independent tab.

`armlab open` adds `&launcher=PORT` to the link. The panel takes only a number from 1 to 65535,
keeps it for the tab and uses it for **Change device**, which goes to `http://127.0.0.1:PORT/`, the
device list on the computer with the browser. It is not a credential and is never sent to the
agent; the list has its own pairing.

Send `X-Armlab-Tab` with API calls and open the WebSocket with subprotocols `armlab.v1` and
the tab token. The server selects only `armlab.v1`. Camera URLs use the browser cookie for
same-origin image requests. The socket's status message includes `operator` for that tab and
`control_free`, true while no live tab has control. The panel takes free control once, in the first
seconds after a page opens.
`POST /api/session/take` requires a live socket and refuses while another tab has control.
`POST /api/session/release` gives up control. A viewer can send stop and emergency stop.
Other commands and changes require control. Long enough loss of the operator connection still
ends an unattended recording even if viewers are connected.

The browser receives 401 when pairing is required, 403 when it lacks the tab or operator
credential, and 409 when control is unavailable. Sessions clear when the agent stops.
Compare the response before reporting a confirmed E-STOP.

The unauthenticated `GET /api/health` returns the panel protocol revision, `mode` (`setup` or `run`), the compatible boolean `setup`, `sim` (virtual follower), `transitioning`, and `generation`. `armlab status`
uses the private local key to read status. That key also authorizes creating pairing tickets.
The shutdown key has a separate purpose. The system assumes a trusted local OS account and a
verified SSH host. See the [OWASP session guidance](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html)
and [WebSocket guidance](https://cheatsheetseries.owasp.org/cheatsheets/WebSocket_Security_Cheat_Sheet.html).

### Keys of AI apps

An AI app is a program outside the browser (see [usage.md](usage.md#connect-an-ai-app)). It sends
`Authorization: Bearer armlab_...`, and that key opens `/api/assistant/tools` and
`/api/assistant/call`, nothing else. A request there with an `Origin` or `Sec-Fetch-Site` header is
refused with 403: browsers send them, and a page must not use a key. Only the tab with control makes
and deletes keys. The key is shown once; the agent keeps its SHA-256 digest in
`<state>/assistant/keys.json`. The optional pictures permission allows `episode_look` to return
pictures of recordings. Old keys have it off. A deleted key is refused with 401 from the next
request on. A movement of the simulated arm that its app began ends and the arm stops; any other
call that is running is finished. If another agent of the same computer deleted it, `arm_stop`
can still work until this agent reads the file again, because a stop never waits for the disk.
One key may have 4 calls at once and 60 a minute (429); `arm_stop` is not counted and never waits
for other calls. A call that moves the simulated arm ends, and the arm stops, when its connection
is closed.

`propose_labels` requires both act and pictures permission. Each call accepts 1–50 labels
and a suggestion can hold 1000. Episodes count from 1, verdicts are `completed`, `failed`,
`cut_short` or `unsure`, and `why` is null unless failed (one of reach, grip, drop, miss,
help, other or null). `seen` is one line of 1–200 characters. Labels merge for the same app,
dataset id and size, with the newest verdict for each episode winning. When size changes the
next suggestion replaces the old labels; a different dataset id leaves a stale suggestion for
the person to dismiss, and stale labels remain in the API with `problem` set so the panel hides them.

## Endpoints

| Method | Path | Description |
|---|---|---|
| GET | `/` | The panel; 503 with a link to `/old` when it is not compiled |
| GET | `/old` | The old panel, until the next version |
| GET | `/next` | Leads to `/` (307), where the panel was while it was being built |
| GET | `/api/robot` | The robot: `{kind, title, joints: [{name, title, group, unit}], model3d, can}` |
| GET | `/api/settings` | Device values, per-field `fields` (`needs`, `locked`) and revision, storage, training limit and revision, read-only targets and safety |
| POST | `/api/settings/device` | Apply `{changes, revision}` and return `{backup, changed, applied}` (`"live"` or `"restart"`) |
| POST | `/api/settings/training` | Save `{max_job_usd, revision, confirm_increase?}` |
| POST | `/api/sim` | Operator only. Switch between real arm and simulation (`{sim: true\|false}` -> `{sim}`) while disconnected and idle; 400 on non-boolean, 409 when busy, in setup, missing MuJoCo, or on built-in `sim` |
| POST | `/api/target` | Operator only. Go to the other arm in one request, also while connected: `{to: "sim"\|"real", leave: "rest"\|"release"\|null}` -> 202 `{switch}`. It stops teleop, moves the real arm to its rest pose (`rest`) or lets it go where it is (`release`), changes, and connects the simulated arm; the real arm is never connected. Progress, and why it ended, is `switch` in the status. A stop, an E-STOP or a closed tab gives it up. With `scene` (a name; `to` is `sim`) a simulated arm gets another scene, or the same one anew: teleop stops, the arm disconnects, changes the scene and connects again. 409 with `code`: `needs_choice` (connected, `leave` missing), `needs_rest`, `busy`, `locked`, `unavailable`, `scene` (there is no such scene, or its file is broken: the arm stays connected) |
| POST | `/api/trash/restore` | Restore `{entry, root}` and return `{name}` |
| POST | `/api/trash/empty` | Permanently delete only the supplied `{entries, root}` and return `{deleted}` |
| GET | `/api/record/take?token=` | The preview pictures of the take that waits in `review`; `token` is its `job.phase_token`. `application/octet-stream`: `{"times": [s, ...]}` and then one JPEG per time, every part behind its length (4 bytes, big-endian). No pictures when the preview is off while recording. 409 when that take does not wait any more |
| GET | `/api/status` | Current `StatusSnapshot` |
| GET | `/api/benchmark/samples?after=0` | Read-only buffered control-loop tick samples after `after` (`{generation, next_seq, dropped, rss_current_mb, rss_peak_mb, samples}`); requires a paired viewer tab |
| POST | `/api/cmd` | Send a command; returns `ack`, `error`, or `pending` for a tracked command |
| GET | `/api/cmd/{request_id}` | Current result of a tracked command |
| POST | `/api/estop` | Emergency stop (no body, fast path) |
| POST | `/api/stop` | Stop (fast path) |
| POST | `/api/datasets/{name}/delete?dataset_id=...` | Move a writable dataset to its trash. Returns `{ok, moved_to}` or `{ok: false, error}` with 400 (bad name), 404 (missing), 409 (busy, ambiguous or stale selection) or 500 (move failed). |
| GET | `/api/hub` | Agent account status `{state, user, orgs, token_source, computer, checked_at, reason}`. Cached for 30 seconds unless `?refresh=1`. Only the credential source is exposed. |
| GET | `/api/hub/login` | The sign-in with a code: `{state, user_code, url, expires_in, user, error, sign_in_problem, sign_out_problem}`. State is `idle`, `starting`, `waiting`, `saving`, `done`, `denied`, `expired` or `failed`. Only the tab in control gets `user_code` and `url`. A problem says why the panel cannot sign in or out on this computer. |
| POST | `/api/hub/login` | Ask Hugging Face for a code, or return the one that waits. 409 with `error` while a transfer or the start of a training uses the login. |
| POST | `/api/hub/login/cancel` | Forget the code. One approved later is not saved. |
| POST | `/api/hub/logout` | Remove the login in use from this computer. Other saved logins stay. |
| POST | `/api/datasets/{name}/hub-check?dataset_id=...` | Operator only. Check the recorded upload and return `{state, checked_at, detail}`. A stale or ambiguous selection returns 409. |
| POST | `/api/datasets/merge/check` | Operator only. `{datasets: [{name, dataset_id, source?}]}` with two or more datasets; `source` (`real`, `sim`, `mock`) only for one that does not say so itself. Reads them without changing anything and returns `plan`: `ok`, `episodes`, `frames`, `bytes`, `by_source`, `summary` and the texts in `blockers`, `problems` and `warnings`; `ask` holds the ids of datasets whose source is needed. Paths are refused (400). 409 while recording, while a model runs, for a stale selection, a dataset in use or when a newer check replaced this one; 503 without LeRobot's packages. |
| POST | `/api/import/folders` | Operator only. Optional `path`. Returns `path`, `parent`, `shortcuts`, up to 500 `folders` with name, path and dataset flag, and `truncated`. Forbidden paths return 403, missing folders 404. |
| POST | `/api/import/preview` | Operator only. Send `{source: "folder", path}` or `{source: "hub", repo_id, revision?}`. Returns `plan` with name suggestion, counts, sizes, cameras, tasks, warnings, training problems, blocking problems, pinned revision and approval. Unreadable sources return 409. |
| POST | `/api/import` | Operator only. Repeat the preview request with `name` and `approval`. Returns 202 with job `id` for `import_folder` or `import_hub`. Invalid names return 400, conflicts 409. Preview again on `review: true`. Use the job log and cancel endpoints below. |
| POST | `/api/jobs/preview` | Preview a transfer before submission. The plan includes `approval`, Hub `account`, `visibility` and optional `remote_status`, or SSH `changed_same_size`. Pass the approval in `params.approval` when submitting. A changed Hub approval returns 409. |
| GET | `/api/targets` | The SSH targets of `targets.yaml`: `{targets: [{name, ssh}], error?}` |
| GET | `/api/jobs?limit=50` | Background jobs, newest first: `id`, `kind`, `dataset`, `state` (`queued`, `running`, `done`, `failed`, `cancelled`, `lost`), `progress`, `phase`, `message`, `revision` (the Hub data commit an upload created, or null), `dataset_id` (the dataset it was started for, or null), `sources` (the names of the datasets a merge reads, or null), `created_at` |
| POST | `/api/jobs` | `{kind, dataset, dataset_id, params}` starts one: 202 `{id}`, 400 for a bad request, 409 for a selection conflict or a busy dataset. A 409 with `review: true` means that what was approved has changed: preview again. Kinds: `delete_episodes` (`params.episodes`: numbers from 0), `hub_push` (`params.repo_id`, `private` (default true), `license`), `ssh_send` (`params.target`), `merge_datasets` (`dataset` is the new name, without `dataset_id`; `params.datasets` as in `/api/datasets/merge/check`; a name in use returns 409) |
| POST | `/api/sim/episodes` | `{name, scene, episodes, variation, seed?}` starts a job that makes a new dataset of simulated episodes: 202 `{id}`. `episodes` is from 1 to 500, `variation` is `place`, `look` or `all`, `seed` is below 2,000,000,000 (the ones above are kept for testing models); without it a new one is drawn. 400 for a bad request, 409 for a name in use, a scene that failed its check or a running recording, 503 when something has to be installed first |
| GET | `/api/jobs/{id}/log?tail=200` | The end of a job's output |
| POST | `/api/jobs/{id}/cancel` | Stop a waiting or running job |
| GET | `/api/training` | `{runs, look, unknown}`. `runs`: the known trainings, newest first, as last confirmed: the last 50, and older ones that are still open or left a model. No Hugging Face request. `look` is true when `/refresh` would look for trainings of other computers, `unknown` counts those that could not be read. Each run has `id`, `dataset`, `account`, `flavor`, `minutes`, `max_usd`, `state` (`submitting`, `submission_unknown`, `scheduling`, `running`, `done`, `failed`, `cancelled`), `message`, `url`, `step`, `steps`, `revision`, `output`, `output_url`, `output_state` (`pending`, `verified`, `missing`), `output_revision`, `created_at`, `checked_at`, `check_error`, `finished_at`, `open` (there is still something to ask), `loss` and `loss_step` (the last one printed), `loss_broken` (that loss was not a number), `elapsed_s`, `left_s` (an estimate), `late` (it will not finish within its minutes) and `cost` (US dollars until now, without storage); `read_to` and `history_open` (with `loss_step`, they change when `/metrics` has something new); `start` (`scratch`, `resume`, `finetune`), `parent_model` (the repository it started from), `base_step` (the step it went on from, else 0), `checkpoint_step` (the newest complete checkpoint), `batch_size`, `dataset_repo` and `imported` (started on another computer). A time or cost that is not known is null; `late` and `loss_broken` are then false |
| GET | `/api/training/hardware` | GPUs of Hugging Face Jobs with their price now, `max_job_usd` and the default options |
| GET | `/api/policy-kinds` | The model kinds arm-lab can train and run: `{kinds: [{name, title}]}` |
| POST | `/api/training/preview` | `{dataset, dataset_id, options}` with `options` `{steps, batch_size, flavor, minutes}`: the plan, with `max_usd`, `approval` and `maybe_running` (IDs of earlier trainings that were most likely not started). `dataset_id` is optional. `parent`, the ID of a training, starts from its model: with `dataset` on that data from step 0, without it the training goes on with its own data and `steps` is the new total. Starts nothing |
| POST | `/api/training/start` | The same with `approval`: starts one paid training, 202 `{run}`. `card: {chat, id}` when it is the one on a card of the chat: that card is then paid for at most once (409 `code: "decided"`), and stays as `starting` when nobody can tell whether it began; with the state `submission_unknown` it may or may not have started. A 409 with `review: true` means that what was approved has changed; a 500 that it may be running but could not be recorded |
| POST | `/api/training/refresh` | Ask Hugging Face about the unfinished trainings, for about 30 seconds and those that waited longest first, and at most every five minutes look for trainings that other computers started (not with `{"look": false}`); answers like `GET /api/training` |
| GET | `/api/training/{id}/model` | Returns the current model details as `{ok, model: {id, commit, finished, checkpoint_step}}` |
| GET | `/api/training/{id}/metrics` | The loss and extra metrics history kept on this computer: `{points, spacing, first, steps, bad, more, has}`, at most 500 points `{step, time, loss, l1, lr}` `spacing` steps apart, and one more between two of them where a loss was not a number; a `loss` that was not a number is null, and `bad` counts them all. `more` aligns with the chosen steps (`{step, grad, epoch, rate, data_s, step_s, mem_gb}`, null where missing or damaged), and `has` lists only the extra fields that have at least one value. Empty for runs kept without extra metrics. No Hugging Face request |
| GET | `/api/training/{id}/log?tail=200` | The end of a training's output |
| POST | `/api/training/{id}/cancel` | Stop a training |
| GET | `/api/models` | `{models}`: the finished models that this arm may run, each with `id` (of its training), `dataset`, `steps`, `finished_at`, `downloaded`, `problem` (why this device cannot run it), `calibration_known` (false: the recordings do not say which calibration the arm had, so it cannot be compared), `job` (its newest download: `id`, `state`, `progress`, `message`) and `tries` (`id`, `worked`, `seconds`, `end`, `at`, `target`: `real`, `sim`, `mock`, or `unknown` for a result from before this was kept; the runs of a blind round are left out until it is closed) |
| POST | `/api/models/{id}/download` | Queue the download of a model and of its recordings' joint values, 202 `{job}` |
| POST | `/api/models/{id}/load` | Start the process of a downloaded model; `policy` in the status says when it is ready. Moves nothing. Refused with 409 while a recording or a model runs |
| POST | `/api/models/unload` | End the process of the loaded model |
| POST | `/api/replay/load` | `{dataset, dataset_id, episode}` (counted from 0): read an episode for `replay_home` and `replay_start`; `replay` in the status shows it. Moves nothing. 400 when it cannot be played, 409 when not now or, with `code: "unsupported"`, not on this device |
| POST | `/api/replay/unload` | Let go of the loaded episode |
| POST | `/api/models/{id}/try` | `{attempt, worked}`: note the result of the last run (`policy.attempt`) |
| GET | `/api/evaluations` | `{rounds, broken}`: the evaluation rounds, newest first (`id`, `title`, `target`, `created_at`, `closed_at`, number of `models`, `done` and `total` tries, and per model `results` `{worked, total}`, null while a blind round goes on), and the names of the files that cannot be read |
| POST | `/api/evaluations` | `{title, models, places, seconds, look_every_s, blind}`: make a round of tries, 201 `{round, report}`. One to four models; every model gets every place (1 to 100 numbers) once, in a mixed order that is fixed now. The agent adds `target`, and in the simulation (which must be connected) the `scene` and a `seed` for every place. `blind` mixes the order of `models` too |
| GET | `/api/evaluations/{id}` | `{round, report}`: the whole round with its `plan` and `tries`; per model the results with a 95% Wilson range, the median time and the reasons; for two models the places where they differ and the exact McNemar `p`; `few`: a model has fewer than 20 tries |
| POST | `/api/evaluations/{id}/try` | `{n, attempt, worked, why?, note?, auto?}`: the result of the run that was started with `trial` `<id>/<n>`. `worked: null`: it does not count and the try comes again. The same `attempt` again corrects its result; another run cannot replace it. `why`: `reach`, `grip`, `drop`, `miss`, `help` or `other`. Refused with 409 for a run of another try, arm or scene. Also counts for the model |
| POST | `/api/evaluations/{id}/close` | End the round early. Its results stay |
| POST | `/api/shutdown` | Shut the agent down cleanly (close the dataset, park); used by `armlab stop`. The agent answers until the arm is released, so `/api/estop` and `stop` end the park; other commands are refused. Needs the `X-Armlab-Stop-Token` header with the token `armlab start` gave the agent; 403 otherwise, and always 403 for an agent started without a token |
| GET | `/api/camera.mjpg` | MJPEG live preview (503 when the preview is off, or when four are open in this browser: the other connections stay free for requests such as E-STOP) |
| GET | `/api/camera/snapshot.jpg` | One full-size JPEG |
| GET | `/api/episodes?dataset_id&offset&around` | One page (200) of a dataset's episodes, from `offset` or, with `around`, the page of that episode (the first page when it is not there): `total`, `offset`, `fps`, `cameras`, `quality_known` and `episodes` (`index` from 0, `length` in frames, `duration_s`, `task`, `success` as in `last_episode`, `problems`: any of `timing`, `arm_still`, `gripper_still`, `missing_file`). These routes only read; none names a path. 400 with the reason when the dataset cannot be shown, 404 for an unknown id, 409 while it is being recorded. |
| GET | `/api/episodes/{index}?dataset_id` | One episode: the fields above, `joints`, `source`, `gripper_turn` (degrees, in simulation) and at most 600 moments: `t` (s), and for each of them a row of `action` (commands) and of `state` (measured), null where a value is missing. |
| GET | `/api/episodes/{index}/frames?dataset_id` | Every frame as little-endian float32: `t`, then the `action` and the `state` of each joint; NaN where a value is missing |
| GET | `/api/episodes/{index}/clip?dataset_id&camera` | The episode alone as an MP4, at most 640 px wide, or 202 `{preparing: true}` while it is being made: ask again about once a second. One is made at a time; one that nobody has asked for in 5 s gives way to the next. 400 with the reason when it cannot be made (the next request tries again), and while recording for a clip that is not there yet. |
| GET | `/api/datasets` | Datasets found under the write and read roots, including local `revision_status`, `hub_revision` (the data commit of the last verified upload, or null) and the last `hub_state` (state and check time, or null). No Hub request. |
| GET | `/api/datasets/summary` | Summary across datasets without local paths: `{datasets, episodes, seconds, bytes, by_source: {real, sim, mock, unknown}, attention, tasks: [{text, episodes}], pending}`. Disk sizes are measured in the background and cached until a dataset changes; `pending` counts datasets not yet measured. Scanning does not start and stops while recording. |
| GET | `/api/config` | Safe summary of the device configuration, including `mode`, `setup`, `sim`, `sim_switch` (null or refusal reason), `sim_switch_available`, `transitioning`, `generation`, `setup_cancel`, `recording_unavailable` (a blocking message or null), `preview_unavailable` (why no camera picture can be made, or null), `needs_setup` (no device of this computer: a built-in arm runs), `uncalibrated` (arms without a calibration file, which Connect would refuse), the current `setup_profile` when re-running setup (null in a first setup), and `setup_id`, another one for each setup, also after a restart (null in run mode) |
| POST | `/api/setup/begin` | Begin a first setup from the built-in arm, or re-run setup for the current user device, while disconnected and idle |
| POST | `/api/setup/save` | Save the device and start run mode, disconnected |
| POST | `/api/setup/cancel` | Return to the arm that ran before the setup |
| GET/POST | `/api/setup/*` | Existing wizard operations, accepted in setup mode; 409 in run mode except begin |
| POST | `/api/setup/calibrate/start`, `/cancel` | Optional `attempt`: a name the panel gives to one start. A start whose attempt was cancelled, or used before, is refused, also when it arrives late. Optional `stops`: the count of the status when the person pressed; after another stop the start is refused |
| POST | `/api/setup/calibrate/home`, `/finish`, `/save` | Optional `attempt`: refused when another calibration is running |
| GET | `/api/setup/calibrate/status?attempt=…&stops=…` | `attempt_done` is true when that start can no longer run. Until then an `idle` does not mean that no arm is limp |
| POST | `/api/setup/calibration/write` | Optional `sha256`, from the list of files: a file that changed since is refused. Optional `stops` as for `/start` |
| GET | `/api/doctor` | Cached installation checks (no new checks) |
| POST | `/api/doctor` | Run installation checks if the cache is at least 30 s old; paired viewers may also run them |
| WS | `/ws` | Status stream (server → client) and heartbeat / timing pings and optional pongs |
| GET | `/api/assistant/tools` | For the key of an AI app: `{instructions, tools: [{name, description, input_schema, access, read_only, destructive, idempotent, open_world}]}`, only the tools this key may use, and guidance for these. `episode_look` is always there: without the permission it says where a person can give it. `access`: `look` or `act`. The last three are hints with the meaning they have in MCP |
| POST | `/api/assistant/call` | For the key of an AI app: `{name, arguments}` -> `{ok: true, result, link, image, images}`. `link` is a place in the panel, `image` is `{mime, data}` in base64; both can be null. `images` is a list of `{mime, data, label}` with base64 data, empty when none. What a tool refuses is also 200: `{ok: false, error}`, one sentence that says what to do, with `code: "unknown_tool"` when there is no such tool |
| GET | `/api/assistant/keys` | `{keys: [{id, name, access, pictures, created_at, last_used}]}`, times in seconds since 1970 |
| POST | `/api/assistant/keys` | `{name, access, pictures?}` -> `{id, key}`. `pictures` must be boolean, defaults to false. The only answer that has the key |
| POST | `/api/assistant/keys/{id}/delete` | Delete a key; 404 when it is no longer there |
| GET | `/api/assistant/calls` | `{calls: [{t, key, tool, ok, note}]}`: the newest 200 calls, newest first. The arguments are not kept |
| GET | `/api/assistant/proposals` | `{proposals: [{id, kind, by, created_at, reason, dataset, dataset_id, steps, batch_size, continue_from, episodes, labels, problem}]}`: what AI apps suggest, newest first, at most 20. `kind` is `training`, `episode_review` or `episode_labels`; `episodes` count from 1; `labels` is null for other kinds, or a sorted list of `{episode, verdict, why, seen}`; `problem` says why it cannot be used, or not now |
| POST | `/api/assistant/proposals/{id}/dismiss` | Remove a suggestion; 404 when it is no longer there |
| GET | `/api/chat` | The chat of the panel as it is now ([below](#the-chat-of-the-panel-wschat)) |
| GET | `/api/chat/list` | `{chats: [{id, title, at}]}`, the last used one first |
| GET | `/api/chat/{id}` | `{id, title, model, turns, cards}`; 404 when it is not there. Each open card says whether what it is about has `changed`. A turn that is not `over` has no end here yet |
| POST | `/api/chat/message` | `{text, chat, sent?}`, `chat` null for a new one, `sent` a name of up to 40 characters that the turn on `/ws/chat` then has too -> `{chat, turn, stopped}`. The answer comes over `/ws/chat`. A message that is only "stop", "dur", "durdur" or "halt" stops the arm and the turn and asks no model |
| POST | `/api/chat/stop` | End the turn and what it moves, from any tab |
| POST | `/api/chat/answer` | `{answer: "not_now"}` to the question whether the arm may move. Yes is the permission under **AI apps** itself |
| POST | `/api/chat/{id}/cards/{card}` | `{outcome: "started" or "declined"}` -> `{card}`. A training is not started here but with `/api/training/start`, where its price is approved |
| POST | `/api/chat/settings` | Any of `{model, monthly_usd, pictures}` -> the state |
| POST | `/api/chat/{id}/delete` | Delete a chat |
| GET | `/api/experiments` | `{experiments: [{id, state, goal, by, created_at, started_at, ended_at, end, paused}], unreadable: [id]}`. `state`: `planned`, `working`, `waiting_job`, `waiting_person`, `paused` or `ended` |
| GET | `/api/experiments/{id}` | `{experiment}`: the plan, the steps with their results, the notes of the assistant, `best`, what is `left` of the limits, and `names` of the models; 404 when it is not there |
| POST | `/api/experiments/{id}/{what}` | `what` is `start` (a plan), `pause`, `go_on` or `end` -> `{experiment}`; 409 says why not now. `pause` and `end` also stop the assistant if it works for this experiment. A job or a training that runs goes on. `paused`: `stopped`, `estop`, `errors`, `limit`, `scene`, `provider` or `idle` |
| POST | `/api/experiments/{id}/put_aside` | For one of `unreadable`: its file is renamed and kept, so that a new experiment can begin; 409 when it can be read |
| GET | `/api/scenes` | The simulated scenes: `name`, `title`, `task`, `builtin`, `revision`, `modified`, `made_by` (the key of the AI app that saved this version, or null), `check` (`ok` and `problems` of the last check of this version, or null) and, for a file that cannot be used, `problem` |
| POST | `/api/scenes/check` | `{scene}`, saved or not: tries it in a simulation of its own. `report` has `ok`, `problems` (`code`, `object`, `message`, `blocking`; `unseen` is for the gripper as it is turned now), `reach_map`, `speed`, `picture` (JPEG, base64) and `closer` (the same with near views of objects made of parts, or null). A newer check ends the one before (409); 503 without MuJoCo |
| GET | `/api/scenes/{name}` | `{name, builtin, scene, revision, made_by}`; 404 unknown, 422 a file that cannot be used |
| POST | `/api/scenes/{name}/save` | `{scene, expected}`: `expected` is the revision that was edited, or null for a new scene. 409 with `code: "changed"` when something else is stored |
| POST | `/api/scenes/{name}/copy` | A copy under a free name, also of a built-in scene: `{name, revision}` |
| POST | `/api/scenes/{name}/trash` | Moves the file to `scenes/.trash` |
| GET | `/api/scene3d/{name}` | What a simulated scene looks like: `statics` and `bodies` with their shapes, sizes (m) and colours, what its `cameras` see and, unless it is plain `studio`, its `light` (`sources`, `ambient`, `background`), for drawing it in the browser |
| WS | `/ws/live` | Camera pictures and joint values for the panel ([below](#live-pictures-and-joints-wslive)) |
| WS | `/ws/chat` | The state of the chat whenever it changes ([below](#the-chat-of-the-panel-wschat)) |

The installation checks return `{report, age_s, retry_after_s, error}`. `report` is the same shape
as `armlab doctor --json` (`ok`, `failed`, `warnings`, and `checks` containing `id`, `status`,
`name`, `detail`, `fix`). Paths and credentials in panel data are masked. Before the first run,
`report` and `age_s` are `null`. The server runs only one check at a time, caches the result or
failure for 30 seconds, and never runs the checks on the control thread. The agent's own bound port
is a successful check. The cache is refreshed when the agent changes mode.

### Local settings and trash

Paired viewers can read settings. All four POSTs require the operator. Live device
settings (`preview.*`, `datasets.write_root`, `datasets.read_roots`, `loop.record_hz`)
apply without disconnecting or restarting the worker while disconnected, idle or in
teleop (including in `--sim` on a user device file), and are refused while recording,
running a model, replaying, in E-STOP or during a move; changing `datasets.write_root`
also requires no queued or running jobs. Non-live device settings
(`record.streaming_encode`) and `training.yaml` require a managed, disconnected agent
with no recording or queued or running jobs. Send back the corresponding opaque file
revision. Invalid input returns 400. A changed file or busy agent returns 409.

`device` includes `editable`, `reason`, `path`, `revision`, `changed_on_disk`,
`teleop_hz`, `vcodec`, `values` and `fields`. Both `values`, `fields` and `changes` use
dotted keys. Each entry in `fields` gives `needs` (`"live"` or `"reconnect"`) and
`locked` (the refusal reason or null). When the device file changed on disk outside
arm-lab, `GET /api/settings` returns the disk values and revision with
`changed_on_disk: true` and marks every field `needs: "reconnect"`; saving then follows
the disconnected restart path so the full file is reloaded before live saves resume;
empty `changes` do that alone. `storage` (`root`, `free_bytes`, `trash`, `dataset_count`)
always tells of the folder in use. `root` is opaque: it stands for the folder itself, not only for its path. Restore and empty need it back, and are refused
with 409 when another folder is in use by then: it can hold entries of the same names.
Only `preview.fps`, `preview.width`, `preview.quality`, `preview.during_recording`,
`loop.record_hz`, `record.streaming_encode`, `datasets.write_root` and
`datasets.read_roots` are editable. Choose existing folders
within the folder browser's roots. Changing the write root keeps the previous root
readable unless an explicit list replaces it. No datasets move. The agent backs up
the file before writing; if a live apply or restart fails, the backup is restored and
the worker stays unchanged. The response names the backup (or null for an unchanged
file), the changed keys and `applied` (`"live"` or `"restart"`). The built-in demo and
files outside the devices folder are read-only.

`training` includes `max_job_usd` as a decimal string, `revision` and `error`. An increase
returns 409 unless the operator separately confirms it with `confirm_increase: true`.
Targets expose only `name` and `ssh`. Safety settings are read-only.

`storage` includes `free_bytes`, `dataset_count` and `trash`. Each row gives `entry`, `name`,
local ISO time `deleted_at` and `bytes`. Use the exact entry names shown at confirmation.
Missing entries return 404. A restore with an occupied name returns 409.

## Commands (`POST /api/cmd`)

```json
{"type": "teleop_start", "args": {}}
```

| `type` | `args` | Note |
|---|---|---|
| `connect` | — | |
| `disconnect` | `{"park": bool}` | `park: true` goes to the rest pose first (IDLE only) |
| `teleop_start` | — | |
| `stop` | — | hold, torque on (in `TELEOP`, `PARKING`, `POLICY`, `REPLAY`, `RECORDING`, `RESETTING` and `SAVING`; elsewhere nothing moves and it is just acknowledged). If the arm cannot be held (a failed bus read), the state is latched as `ESTOP` (torque stays on) and the reply is an `internal` error, so a follower never keeps following the leader behind a failed stop |
| `estop` | — | hold and latch. With no hardware connected (`DISCONNECTED`) or in `ERROR` there is nothing to latch: it is acknowledged and the state stays. If the hold or the torque-off did not reach the arm, the state is still latched but the reply is an `internal` error that says so (`… Cut the power.`). A press while latched does not write a new goal, unless the earlier hold or torque-off failed: then it is tried again. The panel tries up to three times per press and shows "NOT confirmed" only when every attempt failed |
| `estop_reset` | — | |
| `rest_save` | — | save the current follower pose as the rest pose |
| `sim_gripper` | `turn`: 0, 90, 180 or 270 | turn the simulated gripper on its wrist; joint values stay the same. Refused with a real arm |
| `sim_scene` | `scene`: `cube`, `pencil` or the name of a scene of the user | choose what is on the simulated table; only while `DISCONNECTED`, and kept for later starts. Refused with a real arm |
| `sim_reset` | none, or `{"seed": 0…2147483647}` | put the simulated cube at rest in a new random place, or in the place of `seed`, clear of the arm and the bin; the arm keeps its position, goal and torque. While recording only between episodes (`ready`). Refused with a real arm |
| `sim_joints` | `{"joints": {name: value}, "stops"?}` | move these joints of the simulated arm there, degrees or 0–100 for the gripper, no faster than 90 a second and only within `movable`; the others keep their goals. Sent again on the way, the arm goes on to the new place. The state is `PARKING` with `job.phase` `by_hand` until 0.7 s after it arrived. Simulated and mock arm only, a real arm answers `unsupported` |
| `assistant_allow` | `{"on": bool}` | AI apps may move the simulated arm (`status.assistant`), or no longer: that also stops one that moves it. `unsupported` with a real arm. Only on with a panel open; also while disconnected. It goes off by itself when the tab with control closes or gives it up, at an E-STOP, with a `policy_start` that has a `trial`, or when a person connects, releases or changes the scene. |
| `sim_play` | not for clients | the agent plays a movement that it worked out for an AI app; from outside it is refused. |
| `sim_leader` | — | connect the leader arm that was not plugged in when the simulated arm connected (`leader_missing`). The simulation goes on, with the objects where they are; the leader gets the same checks as at `connect`. `busy` while it is still not plugged in; if it cannot be connected the simulated arm goes on without it. `unsupported` with a real arm and when no leader is missing |
| `rest_go` | — | interpolate to the rest pose |
| `park` | — | `rest_go`, then torque off and disconnect |
| `calib_write` | `{"arm": "follower"\|"leader"\|"both"}` (default `"both"`; the panel sends it) | write the calibration file to the motors, then connect again: the follower lets go meanwhile, also with `"leader"` |
| `record_start` | `{"dataset", "task", "episodes", "episode_s", "countdown_s"}` | prepare a recording session |
| `record_next` | `{"expected_phase_token"?}` | start, skip the countdown, finish or queue the next episode |
| `record_start` with `"only_successes": true` | (with the other `record_start` arguments; default `false`) | simulated arm only, others answer `unsupported`: an episode that ends (time, `record_next` or `record_stop`) while the cube is not in the bin is discarded and recorded again in a new place. One whose result is not known is kept |
| `record_start` with `"append": true` | (with the other `record_start` arguments) | add episodes to the existing dataset; `range` error when it does not fit this setup |
| `record_start` with `"review": true` | (with the other `record_start` arguments; default `false`) | an episode that ends by time or with `record_next` waits in the phase `review` before it is saved: `record_next` keeps it, `record_rerecord` discards it. The arm goes on following. The take waits in memory (or in unfinished video files), so a power cut loses it; a stop, an E-STOP, a fault, a closed tab and the end of the agent save it |
| `record_rerecord` | `{"expected_phase_token"?}` | discard the current episode, or the take that waits in `review` |
| `record_stop` | `{"expected_phase_token"?, "keep"?}` | close the session, saving an episode that has enough frames, or the take that waits in `review`. `"keep": false` discards it |
| `policy_home` | `{"model": id, "stops"?}` | move slowly to the pose the recordings of the loaded model began in |
| `policy_start` | `{"model": id, "seconds": 1…300, "look_every_s": 0.3…10, "stops"?}`, for a try of an evaluation round also `"trial": "<round id>/<n>"` and, in the simulation, `"seed"` | let the loaded model drive the follower. `busy` unless `policy.start_problem` is `null`. `stop`, `estop` and the end of the time all hold the arm in place with torque on |
| `replay_home` | `{"replay": id}` | move slowly to the first pose of the loaded episode. Simulated and mock arm only, a real arm answers `unsupported` |
| `replay_start` | `{"replay": id}` | play the loaded episode: its recorded goals, at its own speed, no joint faster than `policy_max_speed`. `busy` unless `replay.at_start`. The simulated cube is first put where it was. `stop`, `estop` and the end of the episode all hold the arm in place with torque on. Simulated and mock arm only, a real arm answers `unsupported` |
| `preview_set` | `{"mode"?: "off"\|"low"\|"normal", "fps"?: 0<x≤60, "width"?: 320\|640, "view"?: "table"\|"recorded", "angle"?: "behind"\|"side"\|"top"}` | any subset; applied while running, recording is not affected; `view` and `angle` are simulation only |
| `camera_reconnect` | — | reopen the silent cameras now, in the background (IDLE, TELEOP, or between episodes); if all of them deliver, the primary one. The ack means it started, the outcome shows in `camera.problem` and `cameras`. The agent also does this by itself: the primary camera whenever no episode runs, the others only without a recording |

Replies:

```json
{"type": "ack",   "v": 1, "id": "…", "cmd": "teleop_start", "t": 1733760000.123}
{"type": "error", "v": 1, "id": "…", "cmd": "teleop_start", "code": "busy", "message": "state=RECORDING"}
```

Error codes: `schema` (invalid body), `range` (value out of range), `busy` (not allowed in this
state), `version`, `internal`, `unsupported` (known, but not on this device), `stale_phase` (the
recording phase changed since the client read it).

The panel adds a client-generated `request_id` to ordinary commands. A command not taken from the
queue within two seconds is answered `cancelled` if it could still be withdrawn; one that has
started may be answered `pending`, and the client then polls `GET /api/cmd/{request_id}`. The
same id with the same body returns the stored result while it is kept in memory; after a restart
or eviction the GET returns 404.

## States

`state` in a status message is one of:

| State | Meaning | Commands accepted (besides `stop` and `estop`, which every state takes) |
|---|---|---|
| `DISCONNECTED` | No hardware connection | `connect`, `sim_scene` |
| `CONNECTING` | `connect` is running | none |
| `IDLE` | Connected, nothing moves | `disconnect`, `teleop_start`, `rest_save`, `rest_go`, `park`, `calib_write`, `record_start`, `policy_home`, `policy_start`, `replay_home`, `replay_start`, `preview_set`, `sim_gripper`, `sim_reset`, `sim_joints`, `sim_leader`, `sim_play`, `camera_reconnect` |
| `TELEOP` | The follower follows the leader (`job.phase`: `approach`, then `follow`) | `record_start`, `preview_set`, `sim_gripper`, `sim_reset`, `camera_reconnect` |
| `RECORDING` | An episode is being recorded (`job.phase` `approach` or `recording`) | `record_next`, `record_rerecord`, `record_stop`, `preview_set` |
| `RESETTING` | Between episodes (`job.phase` `ready`, `countdown` or `review`); teleop runs, nothing is recorded | `record_next`, `record_rerecord`, `record_stop`, `preview_set`, `sim_reset`, `camera_reconnect` |
| `SAVING` | An episode is written, or the dataset is closed, in the background; the follower keeps following | `record_next`, `record_stop`, `preview_set` |
| `REPLAY` | A recorded episode is played (`job.phase` `placing` until the simulated cube is in its place, then `playing`) | `preview_set` |
| `PARKING` | Moving to the rest pose (`rest_go`, `park`, `disconnect` with `park`) or to where a model or an episode starts (`policy_home`, `replay_home`, `job.phase` `to_start`), or where the simulated arm was sent by hand (`sim_joints`, `by_hand`; only then is that command accepted) | `sim_joints` |
| `POLICY` | A trained model drives the follower (`job.phase` `thinking` until its first plan, then `running`) | `preview_set` |
| `ERROR` | A fault, with `failure_hint` and `message` | `connect`, `disconnect`, `calib_write`, `preview_set` |
| `ESTOP` | Emergency stop latched: no goal is written until `estop_reset` | `estop_reset`, `disconnect` |

`record_start` in `TELEOP` first holds the arm (`IDLE`), opens the dataset and then approaches the
leader again, since opening can take longer than the control timeout. A request that can be refused
at once (a bad value, a name that exists, no camera, a full disk) leaves teleop running; a later
failure leaves the arm held in `IDLE` and says so.

In `RECORDING` the first phase (`approach`) records nothing. Closing the session during it ends the
following at once. `finalizing` (in `SAVING`) goes to `IDLE` after a successful close and to `ERROR`
when the dataset could not be closed; an emergency stop during it latches `ESTOP` and the background
write goes on.

A command that the current state does not list is refused with `busy` (`camera_reconnect` and
`sim_reset` in `RESETTING` are also refused outside the `ready` phase, `record_rerecord` outside
`review`). Legal transitions follow
`armlab/state.py` (`VALID_TRANSITIONS`). The panel keeps a copy of the command table
(`js/state.js`); a test keeps the two equal, and the agent checks every command itself.

## Status (`/ws`, about 10 Hz)

```json
{
  "type": "status", "v": 1, "t": 1733760000.2, "seq": 4211,
  "state": "TELEOP", "mode": "run", "transitioning": false, "generation": 0,
  "hz": 59.8,
  "failure_hint": null,
  "joints": {
    "follower": {"shoulder_pan": 0.3, "shoulder_lift": -81.5, "elbow_flex": 88.8,
                 "wrist_flex": 75.8, "wrist_roll": 2.1, "gripper": 7.0},
    "leader":   {"…": 0.0}
  },
  "temp_c":    {"follower": {"shoulder_pan": 27}, "leader": {}},
  "voltage_v": {"follower": 12.5, "leader": 5.5},
  "calibration": {"follower": {"id": "follower_arm", "match": true, "sha256": "…"},
                  "leader":   {"id": "leader_arm",   "match": true, "sha256": "…"}},
  "job": {"dataset": null, "episode": null, "frame": null, "elapsed_s": null,
          "phase": null, "save_elapsed_s": null},
  "camera": {"fps": 30.0, "age_ms": 12, "preview_age_ms": 53,
             "preview_stale": false, "preview_watched": true, "preview": "normal",
             "preview_fps": 30, "preview_width": 320, "problem": null},
  "host": {"cpu_agent_pct": 22.0, "cpu_total_pct": 11.5, "cpu_cores": 6},
  "ports": {"follower": true, "leader": true},
  "clients": 1,
  "versions": {"agent": "0.3.0", "lerobot": "0.7.1", "lerobot_commit": null}
}
```

- `mode` identifies the active setup or run worker. During `transitioning`, ordinary commands and
  wizard mutations are refused, while status, stop and emergency stop remain available. Pairing and
  the WebSocket stay active through the handoff. Save starts the new worker disconnected. An emergency
  stop received during the handoff is latched before the new run worker can accept Connect. `generation` advances on every successful mode change.
- Joint values are LeRobot's: body joints in degrees from the middle of the calibrated range
  (LeRobot's SO-101 default), gripper 0…100. Voltage in volts, temperature in °C.
- `health_samples` gives, per arm, the age of the last health reading (`age_ms`), the joints whose
  last temperature jumped faster than `max_temp_rate_c_per_s` allows (`suspect_joints`; such
  readings are logged, and still count toward the thresholds like any other: a stop needs
  `confirm_readings` readings in a row) and whether the reading is live (`live`).
- `calibration[arm].diff` is empty while the file matches the motors. Otherwise it maps each joint
  to the fields that differ, as `{field: [value_in_the_file, value_on_the_motor]}`. With no
  calibration file at all, `match` is false and `diff` stays empty.
- `message` is the text behind `failure_hint` (`ERROR`) or the current warning; `torque` is whether
  the follower's torque is enabled (`null` when disconnected or when the worker is late);
  `clients` is, with paired browser sessions, 1 while the operator tab has a live socket and 0
  otherwise (viewers are not counted), and without sessions the number of connections.
- `policy` describes the trained model that is loaded: `model` (id of its training), `name`, `state`
  (`none`, `loading`, `ready` or `failed`), `device`, `answer_ms`, `at_start` and `start_problem`
  (`calibration`, `camera` or `not_at_start`: why `policy_start` would be refused now). After a run
  `attempt` is its id, `attempt_s` its length and `attempt_end` how it ended: `time`, `stop`, `estop`
  or `problem`, with the reason in `message`. `attempt_trial` is the `trial` it was started with, and
  `attempt_seed` tells where the simulated objects were: another seed than the one asked for when
  the arm was in the way. The arm is held at once when the model's process fails
  or the operator tab goes away. When only new plans or fresh camera frames are missing, the plan at
  hand is played to its end and the arm is held half a second later.
- `replay` describes the recorded episode that is loaded: `id` (the commands name it), `dataset`,
  `dataset_id`, `episode` (counted from 0), `seconds`, `source` (`sim`, `real`, `mock` or `null`), `scene` (`cube` or
  `pencil`: where a simulated episode was recorded) and `at_start`: the arm is at the first pose, or `replay_home` ended within 20 units of it and nothing
  moved the arm since (a first goal below the table is not reached exactly). `notes` lists what is not as it was recorded: `scene` (another simulated scene, or
  another version of it when `replay.scene` equals `sim_scene`; in another scene only the arm moves),
  `gripper` (turned differently), `cube` (its place is not known, or the arm was in the way and it
  lies elsewhere) or `no_objects` (not a simulated episode: only the arm moves). `ended` is how the
  last replay (or the move to its start) ended: `time`, `stop`, `estop` or `problem`, with the reason in `message`.
- `worker_stale` is true when the worker is late, independent of background saving.
- `cameras` lists every configured camera by its name in the device file: `primary` (the primary recording camera described by
  `camera.age_ms` and `camera.problem`), `age_ms` of its newest capture and `problem` (`"no frames"`). It is
  empty while disconnected. `ready` is the agent's own answer to "would a recording observation get
a frame from this camera now" (newest capture under 200 ms old); the record button, the checklist
and the agent's refusal all follow it. `problem` means silent for seconds. A silent second camera is
  named in the warning and reopened by the agent, but during a recording only by `camera_reconnect`; no
  episode is recorded until it delivers frames again. `preview_fps` is the rate of its live pictures on
  `/ws/live`; null while nobody looks, and for the primary camera of a real arm (that is
  `camera.fps`).
  In a simulation `source` says which camera of the scene it is (a key of `cameras` in
  `/api/scene3d/{name}`) and `size` how wide and high its pictures are: the panel draws what it
  sees itself. Recordings and models always get the pictures of the simulation. Both are `null` for a real camera.
- `movable` has the lowest and highest value of each joint that `sim_joints` takes; empty while
  disconnected and with a real arm.
- `assistant`: `allowed` (a person lets AI apps move the simulated arm), `grant` (the number of this
  permission; each new one has another), `moving` (the name of the app that
  moves it now, or null), and of the last movement of one its `call`, how it `ended` (`done`, `stop`,
  `estop`, `problem`) and a `message`. `policy.attempt_by` names the app that started the last run of a model.
  `policy.attempt_trying` is true when that run began on a temporary table: it is not counted as a try.
- `leader_missing` is true while the simulated arm is connected without the leader arm of its device,
  because that was not plugged in. Then `joints`, `voltage_v`, `temp_c` and `calibration` have no
  `leader`, `teleop_start` and `record_start` answer `busy`, and `sim_leader` connects the leader
  later (`ports.leader` says when it is plugged in). A real arm never connects without its leader.
- `mock` is true for the demo device, which has no hardware.
- `stops` counts how often Stop or E-STOP was pressed, by any client. A client that sends the next
  step by itself passes the number it knows as `stops` to `policy_home`, `policy_start` and `sim_joints`: after
  another stop they answer `busy`, so nobody's stop is followed by a move that was on its way.
- `sim_gripper_turn` is how far the simulated gripper is turned on its wrist, in degrees
  (`sim_gripper`); null with a real arm.
- `sim_scene` is what is on the simulated table: `cube`, `pencil` or the name of a scene of the user;
  null with a real arm. `sim_scene_revision` is the version of the user's scene that is used: the file is
  read when the scene is chosen and again when the arm connects, never in between. Null for the built-in
  scenes. `sim_scene_trying` is true for a temporary copy, `sim_scene_previous` names its predecessor,
  and `sim_scene_undo` is the token for putting it back.
  `sim_success` says whether its object is in its place now, also outside a recording; null with a
  real arm or when it is not known.
- `sim_scene_id` changes with everything that is in the simulated scene; null while disconnected and
  with a real arm. `sim_seed` is the `seed` of the last `sim_reset`, once the objects are in their
  place and every camera picture shows it; null again as soon as the arm starts to move.
- `camera.preview_view` is `table` or `recorded`, and `camera.preview_angle` is `behind`,
  `side` or `top` (simulation only). Simulation defaults to `table` (`behind`, 640 px) and only the
  selected preview source is sent by `/api/camera.mjpg` and `/api/camera/snapshot.jpg`.
  `preview_set` accepts an optional `view` with those values on simulation devices only.
  `camera.preview_capture_age_ms` is the selected source's capture age. Recording camera
  `age_ms`, `problem` and `cameras` remain independent of the selection. `preview_stale` follows
  the selected view. A simulation process failure uses `sim_lost`; a real leader loss remains
  `link_lost`.

- `camera.age_ms` is the age of the newest primary recording frame. `preview_age_ms` is the age of the
  frame behind the newest JPEG and `fps` the JPEG output rate over the last two seconds, measured
  on the agent (what reaches the browser depends on the network). With `preview_stale` the panel
  drops the image. The live stream's JPEGs (`/api/camera.mjpg`) are made only while a stream is
  open. `preview_watched` says whether a live stream is subscribed (`null` when unknown).
  With nobody watching, `fps` falls to 0 after its two-second window (`preview_age_ms` keeps
  the age of the last JPEG) and `preview_stale` follows the selected view's capture age
  (stale above 500 ms or without a frame), which is what lets a panel decide to open the stream. When the
  first viewer subscribes, the encoder is not reported stale for two seconds while the first JPEG
  is made (a later viewer does not restart that). `/api/camera/snapshot.jpg` makes its own JPEG
  and does not depend on a stream.
- `host` is the CPU load of the agent's computer, refreshed once per second.
  `cpu_agent_pct` is the agent process (100 = one core, like `top`); `cpu_total_pct` is the share
  of all cores (Linux only, `null` elsewhere). `temp_c` is the hottest processor (CPU/SoC/GPU) sensor in
  °C (Linux sysfs, refreshed every 5 s; `null` on macOS/Windows or when nothing is readable).
  It is optional: older clients ignore it.
- `ports` says whether each arm's USB device path exists. It is a filesystem check; motor power
  is only verified by `connect`.
- Fields not measured yet are `null`.

`job` describes a recording or a move: `dataset`, `task`, `episode` (0-based: the one being
recorded, saved or next), `episodes_total`, `episodes_saved`, `frame` (frames of the current
episode), `phase` (see below) and `phase_token` (identifies one visit to a recording phase; send
it back as `expected_phase_token`), `elapsed_s` and `duration_s` (time in the phase and its planned
length: filled for `countdown` and `recording` only, `null` otherwise), `timer_running` (the client may extrapolate `elapsed_s` between
messages, measured at the message's `t`), `countdown_s`, `min_frames_to_save`, `save_elapsed_s` (also for the final close),
`next_queued` ("next" pressed while saving: the countdown starts after the save, unless that was
the last episode or the camera or disk is not ready, which returns to `ready`) and
`stop_requested`. Only while recording with a simulated arm, `cube_in_bin` says whether the cube lies
in the bin now (let go and still for half a second), and with `only_successes` `failed_takes` counts
the episodes that were not kept; otherwise both are `null`. `phase` is `approach` (ramp to the leader, nothing recorded), `review` (a finished take waits, see `record_start`; `take` holds its statistics and `redone` counts the discarded ones), `follow` (teleop),
`parking`, `ready` (waits for `record_next`), `countdown`, `recording`, `saving` or `finalizing`
(closing the dataset, then `IDLE`).

`rest` describes the saved rest pose: `available` (a file exists), `valid` (it was saved with the
current calibration; an invalid one is refused by `rest_go` and `park`), `saved_at` and
`positions`. `available` means a pose was loaded; a file with missing or non-numeric positions is
not loaded.

`metrics` is a free-form map of measurements, all optional and `null` when not measured:

| Key | Meaning |
|---|---|
| `estop_latency_ms` | From the emergency stop request being queued to the arm held, the state latched and an open recording closed (also set by an automatic stop). Not the bus latency alone |
| `tick_p99_ms` | p99 of the time a control tick takes **including publishing the status** (not command handling), over the last 600 ticks, refreshed once a second and when the state changes. The status being published does not yet contain its own tick |
| `tick_jitter_p99_ms` | p99 of how far the spacing of the last 20 to 120 control ticks is from the period (a state change resets it) |
| `max_tick_late_ms` | The worst control-tick delay beyond the expected period seen so far (only delays over 150 ms are recorded; the per-episode value in `job.last_episode` has no such floor) |
| `camera_wait_max_ms` | Longest observation call during the recording (mostly the wait for the camera frame, joint reading included) |
| `camera_dup_frames` | Camera frames reused by a recording observation, summed over the cameras (while a recording is open) |
| `camera_drops` | Times the primary camera, after it had worked, had to be reopened (a manual reconnect counts too) |
| `suspicious_readings` | Temperature readings that jumped faster than `max_temp_rate_c_per_s` since the filter was last reset; the value stays until the next suspicious reading |
| `connect_jump_raw` | Follower only: the largest difference (raw ticks) between a motor's position just before and just after connecting |

`host.disk_free_gb` is the free space where recordings are written. `job.last_episode` describes
the newest saved episode (`index`, `frames`, `wall_s`, `dup_frames`, `late_ticks`,
`max_tick_late_ms`, `camera_wait_max_ms`, `realtime_factor` (simulated time per
elapsed time, null on a real arm; under 0.95 `timing_ok` is false), `timing_ok`, `still_joints` (joint names whose recorded
commands span at most 1 degree or gripper unit), `success` (whether the simulated cube was in the bin
when the episode ended; null on a real arm or when not known; it does not change `timing_ok`)). `/api/datasets` entries also carry
`source` (`sim`, `real` or `mock`: the arm it was recorded with; `mixed` for a merged dataset with more
than one; null when the dataset does not say), `merged` (null, or `sources`: the `name` (null when it was
received from elsewhere), `source` and number of `episodes` of each original, and `by_source`: episodes per source),
`sim_scene` (the scene of the simulated episodes; null without any, or when they are of different scenes),
`successes` (`known`: episodes with a result, `in_bin`: those that ended with the simulated cube in
the bin; null when there is no result), `problems` (dataset findings), `warnings` (advisory motion findings, an array of strings), `timing_problems` (how many episodes are marked) and
`timing_episodes`: of each marked episode its `index` (from 0), `frames`, `dup_frames` and
`missing`, the frames that its duration needed but that were not recorded, and in simulation
`realtime_factor`. A number that the
dataset's own record does not have is null; an episode without a usable index is left out.

Use the opaque `dataset_id` from that list together with the dataset name. Pass it at the
top level of a job request, in the delete query, or in the `record_start` arguments for
`append: true`. Never send a filesystem path. A `linked` row is informational only.
Legacy name-only clients must select an unambiguous dataset. On a stale or ambiguous
selection, refresh the list and ask the operator to choose again. Append reports a
`range` command error for a mismatched folder. The ID identifies a directory, not a data revision.

In `/api/datasets`, `recording_status` is `in_progress` for an open session, `complete` for a
dataset closed successfully, `repaired` for one cleaned up after a crash or a failed save,
`incomplete` for one that failed or was cut short, `invalid` for a closed one that failed its
check, and `null` for datasets that predate this
field.

## `failure_hint`

`arm_missing`, `link_lost`, `sim_lost`, `overtemp`, `undervolt`, `calib_mismatch`, `port_swap`, `save_failed`.

`arm_missing` is a `connect` that did not find the USB adapter of an arm; `message` names the arm.

A lost camera is not a failure: it is reported in `camera.problem` and the arm keeps working.

## Requests from browsers

The agent listens on loopback only, but any web page open in your browser could still send it
requests. The agent therefore refuses (HTTP 403, logged) every request that:

- names a host other than `localhost`, `127.0.0.1` or `[::1]` in its `Host` header (a site
  whose name was made to resolve to 127.0.0.1, known as DNS rebinding), or
- changes something (`POST`, the `/ws` and `/ws/live` WebSockets) and carries an `Origin` other than the
  panel's own address. Browsers always send `Origin` on such requests from another site.

Clients that send no `Origin`, such as `curl`, scripts and `armlab stop`, are not affected. Through
`armlab connect` the panel opens at `http://localhost:<port>`, which passes both checks.

## WebSocket heartbeat

The agent pushes a `status` message about ten times a second. The client answers with any text
frame (the panel sends `ping`, at most every 500 ms and only after a status arrives, because
background tabs throttle timers). A client that sends nothing for `safety.client_ping_timeout_s`
(5 s by default) is dropped: the agent closes the socket and logs the reason (`ping timeout`,
`client closed (code ...)` or a send/receive failure). When the last client is gone the agent
reacts as described in [usage.md](usage.md#if-the-browser-disconnects).

While Diagnostics is visible, the client may substitute a timing ping for a normal heartbeat.
The agent replies on the same socket. The browser measures elapsed monotonic time including
transport through an SSH tunnel, independent of the camera and the agent's wall clock.
A nonce must contain 1–12 ASCII digits. The agent sends at most one pong per socket per second;
other text still counts as a heartbeat. One client ping can be pending at a time.

| Frame | Direction | Meaning |
|---|---|---|
| `ping` | client → server | Heartbeat, no reply |
| `ping:<nonce>` | client → server | Optional timed heartbeat |
| `pong:<nonce>` | server → client | Echo of the timed heartbeat's nonce |

The panel closes and reopens its socket when no status arrives for 6 s (`STATUS_TIMEOUT_MS`).
This limit must not be shorter than the agent's ping timeout: with a shorter one a slow link made
the page reconnect in a loop. The close code and reason are shown in the panel's log. Reconnect
delays are 1, 2 and then 5 s.

## Live pictures and joints (`/ws/live`)

A second WebSocket with the same origin, cookie and tab checks as `/ws`. It is **not** a heartbeat:
control of the arm depends on `/ws` alone. When that one closes, a running model stops at once, a
recording ends after a short wait for the panel to return, and teleop goes on (`docs/usage.md`).

The client says what it wants to see, as JSON of at most 4 KB. Each message replaces the one
before, and `{}` ends everything:

```json
{"cameras": {"front": {"width": 640, "fps": 15}}, "joints": 30}
```

`width` is 160 to 1280, `fps` 1 to 30, `joints` 0 to 30 messages per second. A message that is not
valid closes the socket (1008). The primary camera is sent in the
width set with `preview_set`, the others in the width asked for, up to that one; a name that is not
configured is ignored. Nothing is encoded for a camera nobody asked for.

The agent answers with binary messages:

| Bytes | Content |
|---|---|
| 0 | layout version, `1` |
| 1 | kind: `1` JPEG picture, `2` joint values |
| 2–3 | length of the header, little-endian |
| 4… | the header as JSON, then the payload |

- Kind 1: header `{camera, seq, age_ms}`, payload the JPEG.
- Kind 2: header `{generation, seq, t, follower, leader}` with the joint values, no payload. Sent only
  when they changed. `generation` is that of the status: it says which arm the values belong to. With a simulated arm it also has `objects`: for each body of the scene that can move
  `[x, y, z, qw, qx, qy, qz]`, in metres from the base of the arm with z up, at the same moment as
  `follower`.

The cameras of a simulated arm always show here what is recorded, also while `camera.preview_view`
is `table`.

There is no queue. A slow client gets the newest picture and misses the ones in between.

## The chat of the panel (`/ws/chat`)

A WebSocket with the same checks as `/ws`, and no heartbeat. The agent sends the whole state as JSON
at most ten times a second, and expects nothing:

- `setup`: `ready`, `not_installed` or `no_key`. `model`, `models`, `pictures`, and
  `month: {used, limit, prices_as_of}` in dollars.
- `turn`: null, or `{chat, id, text, t, stopping, items, cards, question}`. An item is
  `{kind: "text", text}` or `{kind: "step", tool, asked, ok, came, why, link, t, s, card}`; `ok` is null
  while the step goes on, `came` is for the model and `why` tells a person why it failed, or is empty. `question` is `{kind: "move", tool}` while the arm waits for a permission.
- `ended`: the turn before, `{chat, turn, how, error}`. `how` is `done`, `cancelled`, `refused` (by the
  model), `key`, `provider` (`money`, `busy`, `down`, `silent`, `unreachable` or `other`), `history`, `failed` (`error: "unsaved"` when it could not be kept) or
  `limit` with `turn`, `month`, `disk`, `steps`, `length` or `context`.
- `changes`: `{chat: number}`. When the number of a chat grows, a card in it was decided or a turn was
  saved late: read the chat again.

A card is `{id, kind, title, body, tool, arguments, outcome, job, turn}`, and `kind` is `training`,
`episodes`, `exam` or `scene_change`. `outcome` is null, `started`, `declined`, `changed` (it did not start)
or `starting`: it was pressed, and what became of it was not noted, for example because the agent
ended just then. Such a card cannot be pressed again.

A refusal is 409 with a `code`: `busy`, `not_installed`, `no_key`, `updated`, `long`, `month`, `decided`,
`changed`, `refused`, `unsure` (it failed while it began: look at Activity) or `over`. Everything but
reading and Stop needs the tab with control.

### The assistant's process

The agent starts `python -m arm_lab_assistant` with one JSON object on each line of stdin and stdout.
The first line is `{type: "start", provider, model, key, agent_url, agent_key}`, and it answers
`{type: "ready"}`.

| Agent → process | |
|---|---|
| `turn` | `{id, system, tools, messages, text, limits, prices}`; `messages` exactly as an `end` gave them |
| `allow` | `{id, n, ok, why}`: whether request `n` may go to the provider |
| `cancel` | `{id}` |

| Process → agent | |
|---|---|
| `reserve` | `{id, n, usd}`: the most that request `n` can cost. It waits for `allow`, also when it tries again |
| `usage` | `{id, n, input, cache_read, cache_write, output}`: what it did use. Without it, `usd` stays spent |
| `text` | `{id, seq, delta}` |
| `end` | `{id, how, error, messages}`: the new messages of this turn |

It calls tools at `/api/assistant/call` like an AI app, with a key that only lives while it runs, and
adds `turn` and `seq` (the order among steps and text). A call for a turn that does not go on is
refused with 409. Anything else on stdout ends the process.

## Versioning

When the schema changes, `v` is incremented (now `1`); the panel shows a warning when a `status`
message carries a `v` it does not know.

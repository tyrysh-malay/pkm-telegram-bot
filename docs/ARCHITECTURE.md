# Architecture

## Current runtime

The repository remains one Python codebase with two runtime processes and two
infrastructure services:

```text
Telegram long polling (optional)
        |
        v
private chat + configured sender-ID gate
        |
        v
FastAPI + aiogram app
        |
        +-- atomic Message + ProcessingTask --> PostgreSQL
        |
        +-- dispatcher: ProcessingTask UUID --> Redis
                                               |
                                               v
                                      Dramatiq worker
                                               |
                          PostgreSQL claim/lease/attempt
                                               |
                                               v
                                  process_text_message(...)
                                               |
                         Artifact + Message done + Markdown
                                               |
                    generate_note success + optional atomic
                         publish_artifact task creation
                                               |
                         dispatcher → Redis → worker
                                               |
                             publish_artifact_to_git(...)
                                               |
                           local commit + Artifact SHA
```

PostgreSQL is the durable orchestration authority. Redis carries actor
messages only; it stores no result or authoritative task state. Delivery is at
least once, and duplicate delivery is expected.

## Artifact-processing boundary

The worker and the supported manual CLI both reuse the Task 006 boundary:

```text
worker or developer CLI
    |
    v
process_text_message(...)
    |
    +--> lock one persisted text Message
    +--> render deterministic format-version-1 Markdown
    +--> publish knowledge-base/inbox/... without overwrite
    +--> insert or validate one Artifact row
    +--> set Message status to done
```

The worker calls this function with a fresh session after committing its task
claim. The function remains responsible for its own transaction, Message lock,
filesystem reconciliation, Artifact row, and `Message.status = "done"`.

PostgreSQL and the filesystem do not share a transaction. Recovery is by
deterministic reconciliation: an exact file without a row is retained and can
be attached to a new row on the next explicit invocation; a valid row with a
missing file can recreate it. Conflicting files and inconsistent rows fail
without replacement or silent repair.

## Local Git-publication boundary

Task 011 owns one reusable local publication stage. A developer can invoke it
manually, and a `publish_artifact` ProcessingTask can invoke the same function:

```text
existing valid Artifact + exact established file
    |
    v
manual CLI or publication worker task
    |
    +--> one local selected-path commit
    +--> Artifact.git_commit_sha
```

The publisher locks the Artifact row and takes one repository-wide filesystem
lock while validating Git state, committing, and finalizing PostgreSQL. It
reuses Task 006 rendering and metadata rules only to validate the existing
Artifact and bytes; it never creates or repairs a note.

Git and PostgreSQL do not share a transaction. A commit that survives a failed
database update remains valid local history and is reconciled on the next
manual or automatic invocation through stable Artifact-ID and path trailers.
No Git remote operation is part of this boundary.

## Components

### App process

Current responsibilities:

* expose liveness and database-readiness endpoints;
* run optional single-process Telegram long polling;
* reject non-private, missing-sender, and non-allowlisted Telegram messages
  before any handler response or persistence;
* atomically persist Telegram text Messages and pending ProcessingTasks;
* run one optional dispatcher loop independently of Telegram polling;
* recover expired queued and running leases and publish due task UUIDs.

The handler does not contact Redis. Telegram acknowledgement means durable
PostgreSQL capture, not processing success. Redis failure does not prevent app
startup, ingestion, `/health`, or database-only `/ready`.

The authorization gate belongs to the app process at the aiogram message
routing boundary. It compares `message.from_user.id` with the immutable
startup configuration and requires Telegram chat type `private`; it performs
no Telegram, PostgreSQL, or Redis lookup. Existing durable ProcessingTasks are
not reauthorized, so this trust boundary changes neither worker behavior nor
the two-process runtime topology.

### PostgreSQL

PostgreSQL stores users, messages, ProcessingTasks, and Artifact metadata.
ProcessingTask owns pending, queued, running, retrying, succeeded, and failed
state, attempts, availability, leases, and errors. Conditional updates and row
locking prevent stale dispatchers and workers from overwriting newer state.

### Knowledge base

`KNOWLEDGE_BASE_PATH` defaults to `knowledge-base`. Current notes use only:

```text
knowledge-base/
  inbox/
```

Development Compose bind-mounts `./knowledge-base` from the host. The
`pkm-notes` launcher mounts the folder saved by the wizard at
`/app/knowledge-base` in both app and worker. Both services use the host
user's UID and GID for the notes mount.

File publication uses a fully written same-directory temporary file and a
hard-link no-replace operation.
Local Git publication additionally requires this exact directory to be an
initialized non-bare Git top-level with an attached branch and repository-local
author identity.

### Worker and Redis

One Dramatiq worker process with one thread receives only a canonical
ProcessingTask UUID. It reloads the task type from PostgreSQL, commits a running
lease, and dispatches either to unchanged Task 006 note generation or unchanged
Task 011 local Git publication. Successful `generate_note` finalization
atomically creates one pending `publish_artifact` task when
`GIT_PUBLICATION_ENABLED=true`; disabling the setting stops only new task
creation, not execution of durable publication tasks. Dramatiq automatic
retries and a Redis result backend are disabled.

Queued leases recover broker loss by returning work to pending. Expired running
leases become retrying with fixed backoff or failed at the attempt limit. A
crash after artifact commit is safe because the later attempt reconciles the
same deterministic Artifact and file.

## Design principles

1. Persist input before downstream processing.
2. Keep one codebase and add runtime processes only when needed.
3. Render durable Markdown bytes deterministically in application code.
4. Make cross-resource recovery explicit rather than pretending PostgreSQL and
   the filesystem are one transaction.
5. Keep Redis as replaceable delivery transport and PostgreSQL as task truth.

## Postponed architecture

Not implemented:

* AI generation;
* voice, image, link, file, or PDF processing;
* remote Git synchronization;
* LangChain, LangGraph, vector databases, RAG, microservices, or Kubernetes.

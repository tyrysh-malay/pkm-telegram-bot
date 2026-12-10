# Project Brief: Personal Knowledge Management Telegram Bot

## Product definition

PKM Telegram Bot captures private Telegram text messages and saves each one
as Markdown in a local folder, including a subfolder of an Obsidian vault.
The project stays focused on local text capture and reliable background
processing.

The app acknowledges a message after PostgreSQL commits it together with its
processing task. The dispatcher sends the task through Redis to a worker,
which writes a deterministic note to `inbox/` and records its file metadata.
Repeated delivery of the same message leaves one note. Local Git publication
is optional.

## Project scope

Search and analysis of the knowledge base through Telegram, including
AI/RAG and manual AI enrichment, are outside the project scope. Telegram
linking wizards, additional operating systems, and installers are also
outside scope.

## Architecture

The repository has two runtime processes. The FastAPI and aiogram app
receives text and dispatches work. A Dramatiq worker consumes tasks through
Redis and writes Markdown. PostgreSQL owns message, task and artifact state.

Markdown files are the human-readable record. They use YAML frontmatter and
stable filenames and can be opened directly in Obsidian.

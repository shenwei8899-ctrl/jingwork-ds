---
kind: upgrade-guide
description: Enterprise model requests validate generation fields and return streaming usage only when requested.
---
# Enterprise model capabilities

English | [中文](guide.zh.md)

## Change

The enterprise Chat Completions endpoint rejects unsupported request fields instead of silently dropping them. It supports `store: false`; response storage is unavailable. Streaming usage follows `stream_options.include_usage`, and response text, reasoning, tool calls and finish reasons use separate fields.

Administrators maintain model context windows, output limits, input types and reasoning mappings in the model management page. Desktop synchronizes these fields on sign-in, model refresh, application focus and the account check every 30 seconds. A disabled reasoning level is removed from the saved enterprise model default.

## Migration

1. For `/api/model-credits/v1/chat/completions`, send supported generation parameters as top-level fields. Configure provider extensions in the management backend, rather than sending connection settings or `extra_body` from clients.
2. Set `stream_options: {"include_usage": true}` when streaming usage is required. Accept a final usage event with an empty `choices` array, followed by `[DONE]`.
3. Before enabling reasoning mappings, remove fixed `reasoning_effort` defaults from the model's standard and extension parameters. Set capabilities in the model editor, refresh Desktop, and confirm the configured capacities and levels appear in model settings.

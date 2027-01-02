// SPDX-License-Identifier: AGPL-3.0-or-later
// `cloudflare:workers` under node:test. workers-oauth-provider imports
// WorkerEntrypoint only to tell a handler class from a handler object; the
// Worker hands it objects, so an empty class is all a test needs.
export class WorkerEntrypoint {}

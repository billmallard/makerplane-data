// SPDX-License-Identifier: AGPL-3.0-or-later
// Types for the one instrument_draw.js call the Worker makes (INS11:
// src/instrument_descriptions.ts re-validates a description on save). Keep in
// step with the .js file.

export interface Refusal { rule: string; path: string; message: string }

export function validateText(
  input: string | Uint8Array,
  opts: { jsyaml: unknown; schema: unknown; tokens: string[]; shippedTypes: string[]; rules?: string[] },
): { doc: Record<string, unknown> | null; refusals: Refusal[] };

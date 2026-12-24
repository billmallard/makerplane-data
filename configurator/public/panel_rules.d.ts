// SPDX-License-Identifier: AGPL-3.0-or-later
// Types for panel_rules.js, so the Worker (TypeScript) can import the same
// module the editor loads. Keep in step with the .js file.

export interface OptionRefusal {
  where: string;
  type: string;
  option: string;
  value: unknown;
  allowed: string;
  message: string;
}

export function describedTypesIn(doc: unknown): string[];
export function optionRefusals(doc: unknown, schema: {
  instruments: Record<string, { options?: Record<string, unknown>; containers?: { name: string }[] }>;
  common_options?: Record<string, unknown>;
}): OptionRefusal[];

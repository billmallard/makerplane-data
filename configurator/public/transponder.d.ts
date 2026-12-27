// SPDX-License-Identifier: AGPL-3.0-or-later
// Types for transponder.js, so the Worker (TypeScript) can import the same
// module the aircraft page loads. Keep in step with the .js file.

export interface Transponder { vfr_code: string }

export const TRANSPONDER_VFR_DEFAULT: string;
export function isTransponderCode(s: unknown): boolean;
export function transponderErrors(meta: unknown): string[];
export function deviceTransponder(meta: unknown): Transponder | null;

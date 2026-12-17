// SPDX-License-Identifier: AGPL-3.0-or-later
// Types for intercom.js, so the Worker (TypeScript) can import the same
// module the aircraft page loads. Keep in step with the .js file.

export type IntercomMixer = "none" | "icom1" | "xplane";
export interface Intercom { stations: number; mixer: IntercomMixer; aux_duck_db?: number }

export const INTERCOM_MAX_STATIONS: number;
export const INTERCOM_MIXERS: IntercomMixer[];
export const INTERCOM_DEFAULT: Intercom;
export const INTERCOM_AUX_DUCK_MIN: number;
export const INTERCOM_AUX_DUCK_MAX: number;
export const INTERCOM_AUX_DUCK_DEFAULT: number;
export function intercomErrors(meta: unknown): string[];
export function deviceIntercom(meta: unknown): Intercom | null;

// SPDX-License-Identifier: AGPL-3.0-or-later
// Types for takeoff_trim.js, so the Worker (TypeScript) can import the same
// module the aircraft page loads. Keep in step with the .js file.

export interface TrimAxis { key: string; label: string; plus: string; minus: string }

export const TRIM_AXES: TrimAxis[];
export const TRIM_MIN: number;
export const TRIM_MAX: number;
export function takeoffTrimErrors(values: unknown, mark?: (key: string) => void): string[];
export function takeoffTrimWarnings(values: unknown): string[];

// SPDX-License-Identifier: AGPL-3.0-or-later
// Types for internet_traffic.js, so the Worker (TypeScript) can import the
// same module the aircraft page loads. Keep in step with the .js file.

export interface InternetTraffic { provider: string; radius_nm: number; api_key?: string }

export const TFCNET_PROVIDERS: string[];
export const TFCNET_DEFAULT: { enabled: boolean; provider: string; radius_nm: number };
export const TFCNET_RADIUS_MIN: number;
export const TFCNET_RADIUS_MAX: number;
export const TFCNET_KEY_MAX: number;
export const TFCNET_CITATION: string;
export function internetTrafficErrors(meta: unknown): string[];
export function deviceInternetTraffic(meta: unknown): InternetTraffic | null;

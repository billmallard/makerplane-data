// SPDX-License-Identifier: AGPL-3.0-or-later
// Types for panel_bindings.js, so the Worker (TypeScript) can import the same
// module the editor loads. Keep in step with the .js file.

export interface PanelBinding {
  key: string;
  condition: true;
  action: string;
  args: string;
}

export const PAGE: { slot: number; key: string; action: string; args: string }[];
export function panelDatabindings(screens: unknown): PanelBinding[];

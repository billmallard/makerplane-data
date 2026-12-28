// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// LIB1 spike (AER-9305), branch B: the properties panel on two elements of our
// own. Light DOM, no shadow root, no build step, no dependency: the panel's
// stylesheet and the token file style everything inside them, and the tests'
// stub DOM sees the same tree it always has (a .field holding its label first
// and its control last).
//
// <ac-field>  wraps one option: ties the label to its control (for/id), so a
//             screen reader names the control by its label, and links the
//             control to its help (aria-describedby), so the help is read on
//             focus. Native controls inside it keep their own keyboard.
// <ac-help>   the option's help: an icon a pointer can hover or tap, and a
//             bubble that also opens while the field's control has keyboard
//             focus. Esc closes it; it stays open while hovered (WCAG 1.4.13).
//             The icon is not a tab stop: the control already carries the help.

(() => {
  let seq = 0;
  const uid = (p) => `${p}-${++seq}`;
  const ICON = '<svg viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="7" fill="none" stroke="currentColor" stroke-width="1.3"/><circle cx="8" cy="4.7" r="0.95" fill="currentColor"/><rect x="7.2" y="6.7" width="1.6" height="5" rx="0.8" fill="currentColor"/></svg>';
  const LABELABLE = "input,select,textarea";

  class AcHelp extends HTMLElement {
    connectedCallback() {
      if (this.tip) return;
      const btn = document.createElement("button");
      btn.type = "button"; btn.className = "help-btn"; btn.tabIndex = -1;
      btn.setAttribute("aria-hidden", "true");
      btn.innerHTML = ICON;
      const tip = document.createElement("div");
      tip.className = "ac-help-tip"; tip.id = uid("ac-help"); tip.setAttribute("role", "tooltip");
      tip.textContent = this.getAttribute("text") || "";
      tip.hidden = true;
      this.append(btn, tip);
      this.btn = btn; this.tip = tip;
      let hover = 0;
      const enter = () => { hover++; this.show(); };
      const leave = () => { hover = Math.max(0, hover - 1); setTimeout(() => { if (!hover && !this.pinned && !this.focused) this.hide(); }, 120); };
      btn.addEventListener("mouseenter", enter); btn.addEventListener("mouseleave", leave);
      tip.addEventListener("mouseenter", enter); tip.addEventListener("mouseleave", leave);
      // A tap pins it open (touch has no hover); a second tap, Esc or a tap elsewhere closes it.
      btn.addEventListener("click", (e) => { e.preventDefault(); this.pinned = !this.pinned; this.pinned ? this.show() : this.hide(); });
    }
    show() {
      const tip = this.tip; if (!tip) return;
      tip.hidden = false;
      // Under the whole field, as wide as it is, so it stays inside the panel
      // and covers the next option rather than the canvas.
      const field = this.closest(".field") || this;
      const f = field.getBoundingClientRect();
      tip.style.left = f.left + "px"; tip.style.width = f.width + "px";
      const th = tip.offsetHeight;
      const below = f.bottom + 4 + th <= innerHeight - 8;
      tip.style.top = (below ? f.bottom + 4 : Math.max(8, f.top - 4 - th)) + "px";
      AcHelp.open?.tip !== tip && AcHelp.open?.hide();
      AcHelp.open = this;
    }
    hide() { if (this.tip) this.tip.hidden = true; this.pinned = false; if (AcHelp.open === this) AcHelp.open = null; }
  }
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && AcHelp.open) AcHelp.open.hide(); }, true);
  document.addEventListener("pointerdown", (e) => { const o = AcHelp.open; if (o && !o.contains(e.target)) o.hide(); }, true);
  // The panel scrolls under a fixed bubble: close it rather than leave it adrift.
  document.addEventListener("scroll", () => AcHelp.open?.hide(), true);

  class AcField extends HTMLElement {
    connectedCallback() {
      if (this.wired) return;
      this.wired = true;
      const label = this.querySelector(":scope > label");
      const control = this.lastElementChild;
      if (!label || !control || control === label) return;
      const target = control.matches(LABELABLE) ? control : control.querySelector(LABELABLE);
      // The help rides out of the <label> into a head row, so it is not part of
      // the control's name and a tap on it never toggles a checkbox.
      const help = label.querySelector("ac-help");
      if (help) {
        const head = document.createElement("div"); head.className = "field-head";
        this.insertBefore(head, label); head.append(label, help);
      }
      if (target) {
        target.id = target.id || uid("ac-ctl");
        label.htmlFor = target.id;
        if (help) {
          help.connectedCallback();
          target.setAttribute("aria-describedby", help.tip.id);
          target.addEventListener("focus", () => { help.focused = true; if (target.matches(":focus-visible")) help.show(); });
          target.addEventListener("blur", () => { help.focused = false; if (!help.pinned) help.hide(); });
        }
      }
    }
  }
  customElements.define("ac-help", AcHelp);
  customElements.define("ac-field", AcField);
})();

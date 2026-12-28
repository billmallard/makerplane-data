// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (c) 2026 Bill Mallard
//
// LIB1 spike (AER-9305), branch A: load the five Web Awesome components the
// properties panel uses, from our own origin. Each module is imported
// directly, not through the autoloader, so only these and what they import
// are fetched; nothing reaches an outside host. (Web Awesome's default icon
// library would fetch from its CDN; the panel uses only the built-in system
// icons, which are inline.)
import "/vendor/webawesome/3.16.0/components/checkbox/checkbox.js";
import "/vendor/webawesome/3.16.0/components/input/input.js";
import "/vendor/webawesome/3.16.0/components/select/select.js";
import "/vendor/webawesome/3.16.0/components/option/option.js";
import "/vendor/webawesome/3.16.0/components/tooltip/tooltip.js";

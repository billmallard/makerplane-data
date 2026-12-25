-- SPDX-License-Identifier: AGPL-3.0-or-later
-- The version a device is served (AGCFG1c, makerplane-data#448). Until now a
-- device pulled its newest save; from here it pulls the version this column
-- names, and a save that does not activate is a draft the device never sees.
-- NULL means no version is active: the pull answers "no config yet".
-- config_activated_at is when it last moved, for the dashboard's "update
-- pending" (a device that pulled after it has the active version).
-- Filled in from today's newest save, so no device changes what it is served
-- at deploy. Additive only: the old Worker never reads this column. A save
-- the old Worker makes between this migration and the deploy does not move
-- it, and stays a draft until it is activated (the safe direction).
ALTER TABLE devices ADD COLUMN active_config_version INTEGER;
ALTER TABLE devices ADD COLUMN config_activated_at TEXT;
UPDATE devices
   SET active_config_version = (SELECT MAX(version) FROM configs WHERE device_id = devices.id),
       config_activated_at = (SELECT created_at FROM configs WHERE device_id = devices.id
                               ORDER BY version DESC LIMIT 1);

/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
#ifndef WL_CAMERA_H
#define WL_CAMERA_H

#include <stdint.h>

/*
 * Verified Nikon Z30 C 1.20 runtime state addresses (read-only observation).
 * Z30-only: portable mods use get_service("wl.camera") (Core API v2) instead, so the
 * same .PAT runs on every body whose Core implements the service.
 */
#define Z30_ADDR_MS_CLOCK         0xC18EB098u /* u32: millisecond system tick */
#define Z30_ADDR_TARGET           0xC1808758u /* u8:  active display target (2 = OSD) */
#define Z30_ADDR_VIEW_KIND        0xC18292ACu /* u8:  0 = photo live view */
#define Z30_ADDR_UI_SERVICE_PHASE 0xC181F6FCu /* u8:  0 = early boot, 1/2 = UI active */
#define Z30_ADDR_OVERLAY_BUSY0    0xC2016904u /* u32: non-zero when setting page open */
#define Z30_ADDR_OVERLAY_BUSY1    0xC20168F8u /* u32: non-zero when setting page open */

static inline uint32_t wl_camera_ms(void) {
    return *(volatile const uint32_t *)Z30_ADDR_MS_CLOCK;
}

static inline uint8_t wl_camera_view_kind(void) {
    return *(volatile const uint8_t *)Z30_ADDR_VIEW_KIND;
}

static inline uint8_t wl_camera_ui_phase(void) {
    return *(volatile const uint8_t *)Z30_ADDR_UI_SERVICE_PHASE;
}

static inline int wl_camera_is_photo_liveview(void) {
    uint8_t phase = wl_camera_ui_phase();
    if (*(volatile const uint8_t *)Z30_ADDR_TARGET != 2u) {
        return 0;
    }
    if (wl_camera_view_kind() != 0u) {
        return 0;
    }
    if (phase != 1u && phase != 2u) {
        return 0;
    }
    if (*(volatile const uint32_t *)Z30_ADDR_OVERLAY_BUSY0 != 0u ||
        *(volatile const uint32_t *)Z30_ADDR_OVERLAY_BUSY1 != 0u) {
        return 0;
    }
    return 1;
}

#endif /* WL_CAMERA_H */

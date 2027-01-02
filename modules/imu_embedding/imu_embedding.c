/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 everburstSun
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* IMU metadata for Gyroflow (imu-embedding preset, docs/imu-embedding.md).
 *
 * While the stock movie writer has a clip open, every gyro and accel sample
 * (ICM-42605) and every recorded frame's time and focal length go into the clip
 * itself, as a Gyroflow protobuf metadata track (telemetry-parser gyroflow.proto:
 * 'meta' handler, 'gpmd' sample entry, "GyroflowTelemetry", one Main message per
 * video frame). No sidecar file. Always on, no menu row.
 *
 * Mutually exclusive with gyro-evr (one IMU, one IMU-task hook, one 32 KB built-in
 * module; build.py refuses both): the back end below is the part of gyro_evr.c v52
 * the recording needs (I2C, FIFO set-up, bias calibration and WL-GYROZ.CFG, shared
 * with gyro-evr), with its names; no e-VR hooks, no stabilizer. Built by
 * tools/build_imu_embedding.py.
 *
 * Clip start / end. The IMU task polls the movie writer state that the stock
 * MOVFS task keeps in RAM (research/imu_embedding/imu_embedding_movfs.py):
 *   S = *(0xC1810EE4) (0 until the writer initialises); S[0] open files,
 *   S[1] newest file id; ctx(id) = S + id * 0x88 + 0x3F0; ctx + 0x64 = path.
 * A clip opens only once the same newest path is seen on two IMU ticks in a row
 * (a reused writer slot still holds the previous path for a moment); it closes
 * when S[0] drops to 0 or another file becomes the newest (4 GB split: each part
 * gets its own track).
 *
 * Frames. imu_frame_hook() runs right after the stock per-frame routine
 * 0x102872F8 (stub in imu_embedding.py at 0x1015E6E4, entered only once this
 * module runs). A frame is the clip's when the routine moved the recorded-frame
 * counter REC_COUNT; the hook puts its u64 time (meta + 0x1758, the 0x101D8300 us
 * clock the gyro samples use too), count, focal length and exposure time (meta +
 * 0x2B00) candidates in a lock-free ring, which the IMU task empties.
 *
 * Gyro. While a clip is open, log_tick() drives the gyro: the FIFO read, packet
 * check and sample clock of gyro_evr.c v52 imu_tick() (16-byte FIFO reads), without
 * the stabilizer's idle decision. The raw samples (and the accelerometer, the stock
 * read of the same IMU tick) go to a temp file DSC_nnnn.~GY next to the clip while
 * it records (the IMU task can't write into a file the writer owns); the per-clip
 * bias (CAL_*) is applied when the track is built.
 *
 * Track. After the writer closes and renames the clip, embed_clip() builds one slot
 * per video frame (fixed SLOT bytes, padded): first / last row readout time
 * (microseconds from the clip's first frame: centre = one capture period + a delay
 * per frame size, -/+ half the readout, readout_centre()), number k+1, exposure time,
 * crop, focal length and the samples of [centre - T/2, centre + T/2);
 * slot 0 also holds the Header (camera, sensor, clip size / rates / readout,
 * imu_orientation "XYZ"). The stock file stays as it is; the slots go into an
 * mdat appended to it and the trak into a second, complete moov after that (the camera's player
 * rejects any change to its moov); the temp file is removed. Diagnostics, only while
 * A:\WL-GLOG.ON is on the card: one report per clip, A:\WL-GLOG-DSC_nnnn.TXT ("WL-GLOG 3").
 * All card I/O goes through the stock file service
 * (0x102C88D0 requests) in the IMU task; the 2 KB gyro FIFO holds 1.28 s at
 * 200 Hz while a write blocks, and the embed runs only between clips.
 */
#include <stdint.h>

/* ---- back end: the gyro part of gyro_evr.c v52 ---------------------------------
 * The pieces of gyro_evr.c v52 the recording needs, with its names: I2C to the
 * ICM-42605 in the stock IMU task,
 * set-up / restore of the stock registers, the stock IMU task period, the bias
 * calibration (0.5 s windows, < 2 dps spread or the stillest of 3, then a ~3 s
 * EMA while still) and WL-GYROZ.CFG (same record, shared with gyro-evr). */
#include "z30_research.h"

typedef void *(*pool_alloc_fn)(uint32_t size, uint32_t flags);
#define POOL_ALLOC ((pool_alloc_fn)0x10211F4Du)
typedef int32_t (*bus_fn)(uint32_t bus);
#define BUS_OPEN  ((bus_fn)0x101DCFE5u)
#define BUS_CLOSE ((bus_fn)0x101DD027u)
typedef int32_t (*bus_xfer_fn)(uint32_t bus, void *xfer);
#define BUS_XFER  ((bus_xfer_fn)0x101DD061u)
#define IMU_ROOT  ((volatile uint8_t *)0xC1807DDCu)
typedef int32_t (*range_fn)(uint32_t addr, uint32_t len, uint32_t op, uint32_t scope);
#define RANGE_SERVICE ((range_fn)0x10035AACu)      /* ARM mode: even address */
#define IMU_HOOK_CELL ((volatile uint32_t *)0xC1832D48u)
typedef int32_t (*fs_write_fn)(int32_t fd, const void *buf, uint32_t len, uint32_t *done);
typedef void (*gz_init_fn)(void *st, const char *path);
typedef uint32_t (*gz_open_fn)(void *st, uint32_t mode, uint32_t zero);
typedef uint32_t (*gz_read_fn)(void *st, void *buf, uint32_t len, uint32_t *done);
typedef uint32_t (*gz_close_fn)(void *st);
#define GZ_INIT  ((gz_init_fn)0x1033829Fu)          /* stock settings-file wrappers */
#define GZ_OPEN  ((gz_open_fn)0x103382A3u)
#define GZ_READ  ((gz_read_fn)0x10338415u)
#define GZ_CLOSE ((gz_close_fn)0x1033832Fu)
#define GZ_WRITE_RAW ((fs_write_fn)0x102C8A6Bu)      /* raw write on the opened fd (st[2]) */
#define GZ_SUCCESS 0x04370080u
#define GZ_MAGIC 0x315A4757u                         /* 'WGZ1' */
#define GZ_MAX 50000                                 /* mdps: sanity limit only */

#define IMU_ADDR 0x68
enum { R_FIFO_CFG = 0x16, R_FIFO_COUNT = 0x2E, R_FIFO_DATA = 0x30, R_SPR = 0x4B,
       R_INTF0 = 0x4C, R_PWR = 0x4E, R_GCFG = 0x4F, R_FIFO_CFG1 = 0x5F, R_WHOAMI = 0x75 };
#define GYRO_CFG_200 0x47      /* +-500 dps, 200 Hz */
#define GYRO_CFG_100 0x48      /* +-500 dps, 100 Hz */
#define GYRO_LSB 65.5
#define TMP_BYTES 2048u
#define CHUNK 128u
#define CAL_US 500000u
#define CAL_TRIES 3u

struct xfer { uint8_t op, pad; uint16_t addr; const uint8_t *tx; uint8_t *rx; uint32_t tx_len, rx_len; };
static struct {
    uint8_t *tmp;
    uint32_t intf0, whoami, odr_us, gcfg, ntrans, io_us, empty_run, per_cfg, per_orig;
    volatile uint32_t busy_imu, paused, req_cfg;
    uint64_t t_last, backoff_until, imu_t, t_armed;
    uint64_t setup_at;                              /* a failed gyro set-up / restore is tried again from then */
    uint32_t setup_fails;                           /* imu_setup() calls a write of failed (since start-up) */
    double bias[3], bsq[3], best_var, best_bias[3];
    uint32_t biased, cal_n, cal_us, cal_tries, cal_var_x100;
} G;
static struct {
    uint32_t cfg;                                   /* 0 logging, 2 idle (stock registers), 1 the clip ended,
                                                       stock registers not back yet */
    uint32_t pwr_stock, gcfg_stock, fcfg_stock, fcfg1_stock;
    int32_t saved[3]; uint32_t have_saved, loaded;
} P;
struct context { uint32_t armed, pad; char text[40]; };

void *memcpy(void *d, const void *s, uint32_t n)
{ uint8_t *a = d; const uint8_t *b = s; while (n--) *a++ = *b++; return d; }
void *memset(void *d, int v, uint32_t n)
{ uint8_t *a = d; while (n--) *a++ = (uint8_t)v; return d; }

static uint32_t bus(void) { return *(volatile uint32_t *)(IMU_ROOT + 0x2C); }
static int imu_ok(void) { return IMU_ROOT[0] != 1 && bus() != 0; }
static int imu_read(uint8_t reg, uint8_t *dst, uint32_t n)
{
    uint32_t b = bus(); uint8_t r = reg;
    struct xfer x = { 1, 0, IMU_ADDR, &r, dst, 1, n };
    if (BUS_OPEN(b) != 0) return 0;
    int32_t e = BUS_XFER(b, &x); BUS_CLOSE(b); return e == 0;
}
static int imu_write(uint8_t reg, uint8_t v)
{
    uint32_t b = bus(); uint8_t d[2] = { reg, v };
    struct xfer x = { 1, 0, IMU_ADDR, d, 0, 2, 0 };
    if (BUS_OPEN(b) != 0) return 0;
    int32_t e = BUS_XFER(b, &x); BUS_CLOSE(b); return e == 0;
}
static uint32_t imu_reg(uint8_t reg) { uint8_t v = 0; return imu_read(reg, &v, 1) ? v : 0x100; }

/* 0: gyro 200 Hz, 8-byte FIFO packets, flushed; 2: the stock registers back. P.cfg
 * changes only when every write went in: a transient I2C error leaves it as it was,
 * and the caller tries again SETUP_RETRY_US later. */
#define SETUP_RETRY_US 100000u
static int imu_setup(uint32_t cfg)
{
    int ok;
    if (cfg == 2) {
        ok = imu_write(R_FIFO_CFG1, (uint8_t)P.fcfg1_stock) & imu_write(R_FIFO_CFG, (uint8_t)P.fcfg_stock) &
             imu_write(R_GCFG, (uint8_t)P.gcfg_stock) & imu_write(R_PWR, (uint8_t)P.pwr_stock);
    } else {
        ok = imu_write(R_GCFG, GYRO_CFG_200) & imu_write(R_FIFO_CFG1, 0x02) & imu_write(R_FIFO_CFG, 0x40) &
             imu_write(R_SPR, 0x02) & imu_write(R_PWR, (uint8_t)(P.pwr_stock | 0x0C));
        G.gcfg = GYRO_CFG_200; G.odr_us = 5000u;
    }
    G.t_last = 0;
    if (ok) P.cfg = cfg; else G.setup_fails++;
    return ok;
}

/* The stock IMU task sleeps cfg->period (cfg = [[IMU_ROOT+4]+0x1A8], +0x20) before
 * the hook: 10 ms while logging, the original value otherwise (gyro_evr.c). */
static void period_ctl(void)
{
    uint32_t b = *(volatile uint32_t *)(IMU_ROOT + 4);
    if (b < 0xC0000000u || b >= 0xD0000000u || (b & 3)) return;
    uint32_t cfg = *(volatile uint32_t *)(b + 0x1A8u);
    if (cfg < 0xC0000000u || cfg >= 0xD0000000u || (cfg & 3)) return;
    volatile uint32_t *per = (volatile uint32_t *)(cfg + 0x20u);
    if (G.per_cfg != cfg) {
        if (G.per_cfg && G.per_orig) *(volatile uint32_t *)(G.per_cfg + 0x20u) = G.per_orig;
        G.per_cfg = cfg; G.per_orig = *per;
    }
    if (G.per_orig < 30u || G.per_orig > 100u) return;
    uint32_t want = P.cfg != 2 ? 10u : G.per_orig;
    if (*per != want) {
        *per = want; barrier();
        if (*per != want) G.per_orig = 0;        /* not writable: leave it */
    }
}

/* gyro_evr.c integrate() without the angle: bias calibration and tracking only */
static void integrate(int16_t gx, int16_t gy, int16_t gz)
{
    double r[3] = { gx / GYRO_LSB, gy / GYRO_LSB, gz / GYRO_LSB };
    if (!G.biased) {
        for (int i = 0; i < 3; i++) { G.bias[i] += r[i]; G.bsq[i] += r[i] * r[i]; }
        G.cal_n++; G.cal_us += G.odr_us;
        if (G.cal_us >= CAL_US) {
            double m[3], vmax = 0;
            for (int i = 0; i < 3; i++) {
                m[i] = G.bias[i] / G.cal_n;
                double var = G.bsq[i] / G.cal_n - m[i] * m[i];
                if (var > vmax) vmax = var;
            }
            if (G.cal_tries == 0 || vmax < G.best_var) {
                G.best_var = vmax; for (int i = 0; i < 3; i++) G.best_bias[i] = m[i];
            }
            G.cal_tries++;
            if (vmax <= 4.0 || G.cal_tries >= CAL_TRIES) {
                for (int i = 0; i < 3; i++) G.bias[i] = G.best_bias[i];
                G.biased = 1; G.cal_var_x100 = (uint32_t)(G.best_var * 100.0);
            } else {
                for (int i = 0; i < 3; i++) G.bias[i] = G.bsq[i] = 0;
            }
            G.cal_n = 0; G.cal_us = 0;
        }
        return;
    }
    double d0 = r[0] - G.bias[0], d1 = r[1] - G.bias[1], d2 = r[2] - G.bias[2];
    double kb = (double)G.odr_us / 3000000.0;
    if (d0 * d0 < 9.0 && d1 * d1 < 9.0 && d2 * d2 < 9.0)
        for (int i = 0; i < 3; i++) G.bias[i] += (r[i] - G.bias[i]) * kb;
}


static int32_t mdps(double v) { return (int32_t)(v * 1000.0 + (v < 0 ? -0.5 : 0.5)); }

/* A:\WL-GYROZ.CFG, the gyro-evr record: 'WGZ1', bias mdps x3, ~(xor of the four) */
static const char GZ_PATH[] = "A:\\WL-GYROZ.CFG";
static void gz_start(uint32_t *st)
{
    for (int i = 0; i < 12; i++) st[i] = 0;
    st[2] = 0xFFFFFFFFu;
    GZ_INIT(st, GZ_PATH);
}

static int gz_load(int32_t b[3])
{
    uint32_t st[12], rec[6] = {0}, n = 0;
    gz_start(st);
    if (GZ_OPEN(st, 0, 0) != GZ_SUCCESS) return 0;
    uint32_t r = GZ_READ(st, rec, 21, &n);
    GZ_CLOSE(st);
    if (r != GZ_SUCCESS || n != 20 || rec[0] != GZ_MAGIC) return 0;
    if (rec[4] != ~(rec[0] ^ rec[1] ^ rec[2] ^ rec[3])) return 0;
    for (int i = 0; i < 3; i++) {
        b[i] = (int32_t)rec[1 + i];
        if (b[i] > GZ_MAX || b[i] < -GZ_MAX) return 0;
    }
    return 1;
}

static int gz_save(const int32_t b[3])
{
    uint32_t st[12], rec[5], done = 0;
    rec[0] = GZ_MAGIC; rec[1] = (uint32_t)b[0]; rec[2] = (uint32_t)b[1]; rec[3] = (uint32_t)b[2];
    rec[4] = ~(rec[0] ^ rec[1] ^ rec[2] ^ rec[3]);
    gz_start(st);
    if (GZ_OPEN(st, 0x301, 0) != GZ_SUCCESS) return 0;
    int32_t w = GZ_WRITE_RAW((int32_t)st[2], rec, 20, &done);
    uint32_t c = GZ_CLOSE(st);
    return w == 0 && done == 20 && c == GZ_SUCCESS;
}

/* the gyro just went idle: keep a trustworthy bias that moved by > 0.01 dps */
static void gz_keep(void)
{
    if (!G.biased) return;
    int32_t b[3] = { mdps(G.bias[0]), mdps(G.bias[1]), mdps(G.bias[2]) };
    for (int i = 0; i < 3; i++) if (b[i] > GZ_MAX || b[i] < -GZ_MAX) return;
    if (!P.loaded && G.cal_var_x100 > 400) return;
    if (P.have_saved) {
        int32_t d = 0;
        for (int i = 0; i < 3; i++) { int32_t e = b[i] - P.saved[i]; if (e < 0) e = -e; if (e > d) d = e; }
        if (d <= 10) return;
    }
    if (gz_save(b)) { for (int i = 0; i < 3; i++) P.saved[i] = b[i]; P.have_saved = 1; }
}

/* ---- shared: movie writer poll, the clip's gyro track, logging tick ------------- */
#define MOVFS_HOLDER ((volatile uint32_t *)0xC1810EE4u)
#define MOVFS_IDS 10u                    /* file contexts in S (0x102CB036 caps the id at 10) */
#define MOVFS_CTX(s, id) ((s) + (id) * 0x88u + 0x3F0u)
#define MOVFS_PATH 0x64u
#define PATH_MAX_LEN 32u                 /* stock path object: char[32] + length at +0x20 */
/* The clip's IMU track (docs/imu-embedding.md). While the clip records, the
 * raw gyro / accel samples (and a record wherever the focal length changes) go to a
 * temporary file next to the clip (DSC_0001.~GY) through a 32 KB buffer, written at
 * the end of an IMU tick once 24 KB wait. The stock per-frame routine counts the
 * clip's frames (REC_COUNT); the IMU task keeps the first and last counted frames.
 * After the stock writer has closed and renamed the clip, embed_clip() reads the
 * video track's frame count, works out the capture period (each counted frame is 1,
 * 2 or 4 video frames: 30p / 60p / 120p and slow motion), builds one Gyroflow
 * protobuf sample per video frame from the temporary file and appends them as a new
 * mdat, followed by a second, complete moov: the clip's own tracks and this one. Times are microseconds from the
 * clip's first frame (its stock frame time): Gyroflow draws its gyro graph on that
 * time line (the camera clock would put the graph off the clip). */
#define LOG_BUF 32768u
#define LOG_FLUSH_AT 24576u
/* The diagnostics' time 0: "the IMU task noticed the open file" + MOVIE_START_US,
 * about the first frame (camera, 4K 29.97p). The samples are timed by the frames. */
#define MOVIE_START_US 286000u
#define JUST_ARMED_US 100000u
/* The stock I2C transfer (0x1007F650) waits 1000 ms for the controller's
 * completion event and then aborts and retries (0x1007F6DC, up to 3 times). The
 * controller moves 16 bytes per fill (0x100BF040); longer reads need refill
 * interrupts. Camera, DSC_8140: 14 pauses of 1.02-2.1 s, all inside our hook
 * (outside_ms 10-25), none a failed read, mostly right after another pause (a long
 * catch-up read); the stock 6-byte accel read never paused. So FIFO data is read
 * 16 bytes (2 packets) per transfer, and every transfer over I2C_SLOW_US is logged
 * (camera, DSC_8149: one 1005 ms transfer in 55 s, nothing lost). */
#define LOG_CHUNK 16u
#define I2C_SLOW_US 100000u
/* While logging an I2C failure only waits for the next tick (gyro_evr's 1 s back-off
 * would let the 1.275 s FIFO overflow). */
#define LOG_RETRY_US 20000u
/* Diagnostics of each clip (off by default: only while the card has the file
 * A:\WL-GLOG.ON when the clip opens), written to A:\WL-GLOG-DSC_nnnn.TXT when the clip has
 * been embedded (or when the next clip starts first: embed "pending"). */
#define DIAG_EVENTS 120u
#define DIAG_STALL_US 100000u
#define DIAG_WRITE_US 50000u
#define CHECK_TICKS 50u                   /* re-read the gyro set-up every ~0.5 s while logging */
#define EMPTY_CHECK_US 50000u             /* ... and when no packet came for 50 ms */
/* A pause is "own" (our previous tick: I2C, card write) plus "outside" (the rest of
 * the stock IMU loop, 0x1021C27C). an earlier build also told which stock callback ran in it;
 * on the camera all pauses were our own I2C transfers. */
enum { DE_GAP = 1, DE_STALL, DE_OVERFLOW, DE_DESYNC, DE_CNTFAIL, DE_DATAFAIL, DE_WRITE, DE_STOCK, DE_RECONF,
       DE_AFTER, DE_CLAMP, DE_I2C };
struct diag_ev { int32_t t_ms; uint32_t type; int32_t v[4]; };
/* Accelerometer: the stock accel read just before our hook (0x1021BC38: ACCEL_DATA
 * 0x1F, 6 bytes, stored as read at [IMU_ROOT+4] + 0x22), so no extra I2C. Updated
 * once per IMU tick and held for that tick's gyro samples; the full scale is
 * ACCEL_CONFIG0's (stock 0x6B: +-2 g, 12.5 Hz). */
#define R_ACCEL_CFG0 0x50u
#define ACC_STATE_OFF 0x22u
/* The movie pipeline's per-frame routine 0x102872F8 (frame metadata at ctx+0x144,
 * called by 0x1015DF9E through 0x104762A8 for frames whose metadata starts with 1)
 * counts the frames that go into the clip: REC_COUNT (0xC18C9D70 + 0x10) goes up by one
 * when its state byte says recording (0x102874E8); on the clip's first frame (count 1)
 * it copies that frame's metadata to FF_COPY. The frame stub (imu_embedding.py) calls
 * imu_frame_hook() right after it: a frame is the clip's when it moved REC_COUNT.
 * Camera (2026-11-22): the routine runs for the display frames, about 30 a second
 * in 60p / 120p / slow motion too, 25 in 25p; +0x480, which an early build took for the
 * record state, is not 1 in 25p and is 1 on a few frames before and after the clip.
 * Camera (2026-11-25): REC_COUNT counts video frames (120p: about 4 per call),
 * and goes on for ~19 frames after the file's last; the embed takes the period from it
 * and the frame count from the video track. +0x1758: the frame's 64-bit time on the
 * 0x101D8300 clock (the samples' clock).
 * Focal length: the frame metadata has none (dumps of it: no field in
 * mm, 0.1 or 0.01 mm follows the zoom; +0x2484 / +0x2488, the clip FocalLength tag's
 * offsets in another structure, and +0x258A read 0). The screen shows the focal length
 * while a power zoom moves, from LIVE_FOCAL: 0x1032AC3E reads [0xC2016A68 + 0x37C], in
 * 0.1 mm ("%d.%dmm" / "%dmm"). The hook keeps it per frame; the embed checks it against
 * the clip's own FocalLength tag (NCTG 0x0110920A, the first frame's) and uses the tag
 * for the whole clip when the live value is missing or does not match it.
 * Exposure time: the frame metadata has it at +0x2B00 (u16, 192 * log2(1 / seconds):
 * 1/25 891, 1/50 1083, 1/100 1275, 1/200 1472 in the dumps of 2026-11-25; the same
 * value at +0x2B40, +0x2BD8, +0x2C0C). It is the exposure the NEXT frame is taken
 * with (camera, DSC_8239, 2026-11-28: M mode, fixed ISO, 12 shutter changes; every
 * time the picture got darker one frame after the frame whose metadata changed, the
 * whole picture at once). The hook keeps it per frame like the focal length, the
 * embed applies it one capture period later; the clip's ExposureTime tag (NCTG
 * 0x0110829A, rational seconds, the first frame's) is the check and the fallback.
 * Timing (2026-11-28, 39 clips, docs/imu-embedding.md "曝光时间"): the stock frame time
 * goes with the sensor's readout, not with the exposure (the electronic shutter ends
 * each row's exposure at its readout): the centre row is read one capture period +
 * READ_DELAY_* after it, whatever the shutter; a row's picture is from its readout
 * time - exposure / 2. gyroflow.proto wants exactly that: start / end = the first /
 * last row's readout, exposure_time_us, and Gyroflow takes off half of it. */
#define FF_COPY 0xC2908B40u
#define FF_TS (FF_COPY + 0x1758u)
#define REC_COUNT ((volatile uint32_t *)0xC18C9D80u)
#define META_TS 0x1758u
#define LIVE_FOCAL ((volatile uint32_t *)0xC2016DE4u)   /* 0xC2016A68 + 0x37C, 0.1 mm */
#define NCTG_FOCAL 0x0110920Au                          /* NCTG FocalLength: rational, the first frame's */
#define META_TV 0x2B00u                                 /* exposure, u16: 192 * log2(1 / s) */
#define TV_MAX 3072u                                    /* 1/65536 s; 0: unknown */
#define NCTG_EXPOSURE 0x0110829Au                       /* NCTG ExposureTime: rational s, the first frame's */
#define READ_DELAY_1080 11000u                          /* centre row readout - stock frame time - period */
#define READ_DELAY_4K 18600u
/* Clip bias. The first camera clip (2026-11-21, DSC_8129) showed a bias of
 * 15.5 / 29.6 / -19.6 deg/s with 0.0-0.1 deg/s noise when still, and a ~20 ms
 * start-up transient, so every clip uses a bias chosen from its own first seconds;
 * the frames wait until then:
 *   a still 0.5 s window of the clip (after CAL_SKIP_US; spread <= 2 deg/s, the
 *   gyro_evr still test, and within CAL_AGREE_MDPS of a trusted bias when there is
 *   one: a steady pan is just as "still") -> its mean; else the bias the module trusts
 *   (WL-GYROZ.CFG, or a still calibration this session); else the stillest of the
 *   clip's first 3 windows. */
#define CAL_SKIP_US 50000u
#define CAL_WIN_US 500000u
#define CAL_WINS 3u
#define CAL_STILL_LSB2 17161              /* (2 deg/s * 65.5 LSB)^2 */
#define CAL_MIN_N 20u
#define CAL_AGREE_MDPS 3000               /* a steady pan reads "still": check it against a trusted bias */
enum { SRC_NONE, SRC_SESSION, SRC_CARD, SRC_CLIP_STILL, SRC_CLIP_MOVING };

/* The frame ring (the frame hook in another task writes, the IMU task reads): 1024
 * counted frames, 34 s at 30 a second (the frames of a clip that started while the
 * IMU task was busy wait there). The temporary file: records of 20 bytes in the order
 * the IMU task made them, IMU samples (raw gyro, the tick's raw accel) and, wherever
 * the focal length or the exposure time changes, a lens record (RAW_LENS set in hi,
 * v[0] = focal 0.1 mm, v[1] = exposure as META_TV). */
#define FR_RING 1024u
struct fr { uint32_t lo, hi, n; uint16_t focal, tv; };   /* focal: 0.1 mm (LIVE_FOCAL), tv: META_TV; 0 = unknown */
struct raw { uint32_t lo, hi; int16_t v[6]; };
#define RAW_BYTES 20u
#define RAW_LENS 0x80000000u
struct imus { uint32_t lo, hi; int16_t g[3], a[3]; };
/* The embed's use of L.buf: samples built [0, RBUF_AT), the temporary file read
 * [RBUF_AT, +RBUF_BYTES) (384 records), the frame's IMU samples in WIN_AT (24: a
 * 640-byte slot holds 13, 200 Hz gives 7-9 a frame); all inside LOG_BUF. */
#define RBUF_AT 24576u
#define RBUF_BYTES 7680u
#define WIN_AT (RBUF_AT + RBUF_BYTES)
#define WIN_MAX 24u
_Static_assert(WIN_AT + WIN_MAX * sizeof(struct imus) <= LOG_BUF, "sample window past L.buf");
/* Focal length / exposure changes read from the temporary file that wait for their
 * frame: a change is recorded before the samples of its time (frames_take() at the
 * start of an IMU tick too), up to a stall's worth early; full: the oldest applies at
 * once. Two tails: E.fq_f the next record whose focal length is not applied yet,
 * E.fq_t the next whose exposure is not (one capture period later). */
#define FQ_N 16u
static struct { uint32_t lo, hi; uint16_t focal, tv; } FQ[FQ_N];

/* The stock file service (0x102C88D0: a request of op at +0x9C, waited for; the
 * calls as 0x10595570 makes them: open, seek to the end and back, read, close) */
typedef int32_t (*zf_open_fn)(const char *path, uint32_t flags, uint32_t attr);
typedef int32_t (*zf_rw_fn)(int32_t fd, void *buf, uint32_t len, uint32_t *done);
typedef int32_t (*zf_seek_fn)(int32_t fd, uint32_t unused, uint64_t off, uint32_t whence, uint64_t *pos);
typedef int32_t (*zf_fd_fn)(int32_t fd);
typedef int32_t (*zf_path_fn)(const char *path);
#define ZF_OPEN   ((zf_open_fn)0x102C89C5u)   /* op 5: fd >= 0 */
#define ZF_READ   ((zf_rw_fn)0x102C8A3Bu)     /* op 8: >= 0 */
#define ZF_WRITE  ((zf_rw_fn)0x102C8A6Bu)     /* op 9: 0 */
#define ZF_SEEK   ((zf_seek_fn)0x102C8AC7u)   /* op 11, 64-bit: != 0, *pos = the new position */
#define ZF_CLOSE  ((zf_fd_fn)0x102C89EFu)     /* op 6 */
#define ZF_REMOVE ((zf_path_fn)0x102C8B4Bu)   /* op 15: 0 (0x103384A0) */
#define ZO_READ 0u
#define ZO_UPDATE 2u                           /* read + write, kept (0x301: write, create, truncate) */
#define ZO_CREATE 0x301u
#define ATTR_ARCHIVE 0x20u                    /* the attribute 0x103384A0 / 0x10595570 pass */
#define EMBED_WAIT_US 20000000u               /* how long the renamed clip may take to appear */
#define SLOT_MAX_BYTES 640u                   /* the largest slot (c.slot: 640 / 512 / 384) */

/* Track geometry: the 16:9 video area of the 5600 x 3728 readout (EXIF CropHiSpeed:
 * 5600 x 3144 at 0,292; 3150 keeps the pixels square), 4.196 um pitch (23.5 mm). */
#define SENSOR_W 5600u
#define SENSOR_H 3728u
#define PITCH_NM 4196u
#define CROP_Y 289.0f
#define CROP_W 5600.0f
#define CROP_H 3150.0f
/* Open gate 3:2 (3072 x 2048): 3840 x 2560 of the 1.4x reduced frame. The readout
 * time is computed from the 4K line time and the rows, not measured. */
#define OG_CROP_X 112.0f
#define OG_CROP_Y 27.0f
#define OG_CROP_W 5376.0f
#define OG_CROP_H 3584.0f
#define OG_READOUT_US 23900u
#define IS_4K(width) ((width) > 1920u)
#define IS_OG(width, height) (IS_4K(width) && (width) * 2u == (height) * 3u)

struct cfg {                                     /* the samples' layout, worked out by the embed */
    uint32_t slot, c_us, readout_us, width, height, imu_hz, ratio, nf, vts, vdelta;
    int32_t bias[3];
    float ascale;
    double cap_us;                               /* the capture period */
};

static struct {
    uint32_t n, report, on, ticks, stock_fail, stock_run, overflow, desync, cntfail, datafail, writes, gaps, gap_ms;
    uint32_t reconf, check_tick, empty_checked, stalls, clamps, after_stall;
    uint32_t i2c_slow, max_i2c_us, max_i2c_reg, max_i2c_len;
    uint32_t max_tick_us, max_write_us;
    int32_t max_tick_at, max_write_at;
    uint64_t last_tick, last_sample, exit_us;
    struct diag_ev *ev;
} D;

static struct { struct fr *ring; volatile uint32_t head; uint32_t tail, drops, last_n; } FR;

/* L (the clip being recorded) and E (the clip waiting for its embed) live in the
 * pool (state_alloc), not in the payload: the built-in copy has 32 KB */
struct lstate {
    uint32_t open, cand, dot, cont, split_next;
    uint32_t acc_on, acc_cfg; int16_t acc[3];
    uint32_t ff_seen;
    uint64_t ff_before, cand_ff, ff_ts, ff_at, closed_at;
    uint64_t t0, cand_t;
    int32_t bias[3]; uint32_t bias_src;
    uint32_t cal, cal_n, cal_wins, have_best; uint64_t cal_from;
    int32_t cal_sum[3], best_mdps[3]; int64_t cal_sq[3]; double best_var;
    uint32_t frames_in, n_first, n_last, focal_cur, focal_first, focal_min, focal_max, focal_changes, raw_drops;
    uint32_t tv_cur, tv_first, tv_min, tv_max, tv_changes;
    uint64_t t_first, t_last;
    int32_t fd; uint32_t used, bytes, writes, fails;
    uint8_t *buf, *rd;                     /* rd: RD_BYTES for short card reads (f_read) */
    char vpath[PATH_MAX_LEN], last[PATH_MAX_LEN], cand_path[PATH_MAX_LEN], tpath[PATH_MAX_LEN];
};
static struct lstate *Lp;
#define L (*Lp)

enum { EM_NONE, EM_OK, EM_PENDING, EM_NOFILE, EM_LAYOUT, EM_NOVIDEO, EM_TOOBIG, EM_IO, EM_NOFRAMES, EM_TEMP,
       EM_SUSPENDED };
enum { FS_NONE, FS_LIVE, FS_TAG };              /* where the track's focal length / exposure came from */
enum { T1_NONE, T1_FRAME, T1_COPY, T1_BACK, T1_SPLIT };
struct estate {
    uint32_t pending, result, tries, nf, vts, vdelta, trak, ms, n0, n_last, t1_src, rows, cut, temp_fail, focal0, tv0;
    uint64_t deadline, mov_size, t1, raw_bytes;
    double disp_us;                              /* the counted frames' period */
    struct cfg c;
    /* An embed in progress: it stops at a frame boundary when the camera starts
     * recording another clip, the clip still open (its new length is not on the card
     * before the close), and goes on once nothing records. */
    int32_t mfd;                                 /* the clip, open for update; -1 */
    uint32_t phase, k, have, focal, fq_h, fq_f, fq_t, next_id, movie_dur, suspends, tag_focal, focal_src;
    uint32_t tv, tag_exp_us, exp_src, exp_tv, exp_us;   /* exp_us: tv_us(exp_tv), kept */
    /* A failed embed (embed_abandon): the bytes it left behind the stock part as one
     * free box, and those it could not put in one */
    uint32_t left_free, left_raw;
    uint64_t lo, raw_pos, data_off, total;
    uint64_t moov_at, moov_copy;                 /* the clip's moov, the length of its boxes before udta */
    uint64_t end;                                /* the clip's length as far as our writes went */
    struct raw nx;
    char mov[PATH_MAX_LEN], tmp[PATH_MAX_LEN];
};
/* Two clips may wait for their embed: the one that just ended (Ep[En]) and the one
 * before it (a 4 GB split: the first part may be renamed only at the stop). E is
 * the entry being worked on. */
static struct estate *Ep, *Ecur;
static uint32_t En;
#define E (*Ecur)

/* The frame hook (another task, every frame of the movie pipeline, right after the
 * stock routine): the clip's frames, those that moved REC_COUNT. Called only once the
 * module is armed (the stub checks AUTO_CELL and the run handler slot), and does
 * nothing before the ring is. */
__attribute__((used, noinline)) void imu_frame_hook(const volatile uint8_t *meta)
{
    struct fr *r = FR.ring;
    if (!r || !meta || ((uint32_t)meta & 3u)) return;
    uint32_t n = *REC_COUNT;
    if (n == FR.last_n) return;                  /* not counted: not one of the clip's */
    FR.last_n = n;
    uint32_t h = FR.head;
    struct fr *e = &r[h & (FR_RING - 1u)];
    e->lo = *(const volatile uint32_t *)(meta + META_TS);
    e->hi = *(const volatile uint32_t *)(meta + META_TS + 4u);
    e->n = n;
    {
        uint32_t f = *LIVE_FOCAL, tv = *(const volatile uint16_t *)(meta + META_TV);
        e->focal = (uint16_t)(f >= 10u && f <= 20000u ? f : 0u);
        e->tv = (uint16_t)(tv <= TV_MAX ? tv : 0u);
    }
    __asm__ volatile("dmb" ::: "memory");
    FR.head = h + 1u;
}

static int str_eq(const char *a, const char *b)
{
    while (*a && *a == *b) { a++; b++; }
    return *a == *b;
}

static void str_cpy(char *d, const char *s, uint32_t cap)
{
    uint32_t i = 0;
    for (; i + 1 < cap && s[i]; i++) d[i] = s[i];
    d[i] = 0;
}

static char up(char c) { return c >= 'a' && c <= 'z' ? (char)(c - 32) : c; }

/* Copy the newest movie path out of the writer context and accept only a clip
 * name: NUL inside 32 bytes, a folder, and a ~OV / ~P4 (recording) or MOV / MP4
 * extension. Returns the offset of the '.', or 0. */
static uint32_t clip_path(const volatile char *src, char *dst)
{
    uint32_t n = 0, dot = 0, slash = 0;
    for (; n < PATH_MAX_LEN; n++) {
        char c = src[n];
        dst[n] = c;
        if (!c) break;
        if (c < 0x20 || c > 0x7E) return 0;
        if (c == '.') dot = n;
        if (c == '\\') slash = n;
    }
    if (n >= PATH_MAX_LEN || n < 8 || !slash || dot < slash + 2 || dot + 4 != n) return 0;
    char e0 = up(dst[dot + 1]), e1 = up(dst[dot + 2]), e2 = up(dst[dot + 3]);
    if (e0 != '~' && e0 != 'M') return 0;
    return (e1 == 'O' && e2 == 'V') || (e1 == 'P' && e2 == '4') ? dot : 0;
}

static char *put_dec(char *p, uint32_t v)
{
    char b[10]; int n = 0;
    do { b[n++] = (char)('0' + v % 10u); v /= 10u; } while (v);
    while (n) *p++ = b[--n];
    return p;
}

static char *put_int(char *p, int32_t v)
{
    if (v < 0) { *p++ = '-'; return put_dec(p, (uint32_t)-v); }
    return put_dec(p, (uint32_t)v);
}

static char *put_str(char *p, const char *s) { while (*s) *p++ = *s++; return p; }

static char *put_tenths(char *p, uint32_t v)                 /* 0.1 units as "12.5" */
{
    p = put_dec(p, v / 10u); *p++ = '.';
    return put_dec(p, v % 10u);
}

static char *put_hexn(char *p, uint32_t v, int digits)
{
    const char *h = "0123456789ABCDEF";
    *p++ = '0'; *p++ = 'x';
    for (int k = (digits - 1) * 4; k >= 0; k -= 4) *p++ = h[(v >> k) & 15];
    return p;
}

/* raw LSB (65.5 per deg/s = 131 / 2) to milli-deg/s, rounded */
static int32_t raw_mdps(int16_t raw)
{
    int32_t v = (int32_t)raw * 2000;
    return (v >= 0 ? v + 65 : v - 65) / 131;
}

static uint64_t t64(uint32_t lo, uint32_t hi) { return (uint64_t)hi << 32 | lo; }

static int32_t diag_t(uint64_t when)        /* ms from the estimated first frame */
{
    return (int32_t)(((int64_t)when - (int64_t)L.t0) / 1000);
}

static void diag4(uint32_t type, uint64_t when, int32_t a, int32_t b, int32_t c, int32_t d)
{
    if (D.ev && D.n < DIAG_EVENTS) {
        struct diag_ev *e = &D.ev[D.n];
        e->t_ms = diag_t(when); e->type = type; e->v[0] = a; e->v[1] = b; e->v[2] = c; e->v[3] = d;
    }
    D.n++;
}

static void diag(uint32_t type, uint64_t when, int32_t a, int32_t b) { diag4(type, when, a, b, 0, 0); }

static uint64_t rd64(uint32_t a)
{
    volatile const uint32_t *p = (volatile const uint32_t *)a;
    uint32_t lo = p[0], hi = p[1];
    return (uint64_t)hi << 32 | lo;
}

/* The first-frame metadata copy changed since the clip was first seen: note it */
static void first_frame_check(uint64_t now)
{
    if (L.ff_seen) return;
    uint64_t ts = rd64(FF_TS);
    if (ts == L.ff_before) return;
    L.ff_seen = 1; L.ff_ts = ts; L.ff_at = now;
}

/* signed microseconds a - b, clamped to int32 */
static int32_t us_diff(uint64_t a, uint64_t b)
{
    int64_t d = (int64_t)(a - b);
    return d > 0x7FFFFFFF ? 0x7FFFFFFF : d < -0x7FFFFFFF ? -0x7FFFFFFF : (int32_t)d;
}

static void acc_update(void)
{
    uint32_t b = *(volatile uint32_t *)(IMU_ROOT + 4);
    if (b < 0xC0000000u || b >= 0xD0000000u || (b & 1u)) return;
    volatile const uint8_t *p = (volatile const uint8_t *)(b + ACC_STATE_OFF);
    for (int k = 0; k < 3; k++) {
        uint8_t x = p[2 * k], y = p[2 * k + 1];               /* ACCEL_DATA bytes in read order */
        L.acc[k] = (int16_t)((G.intf0 & 0x10) ? (x << 8 | y) : (y << 8 | x));
    }
}

/* imu_read with its time measured: a transfer that hit the stock 1000 ms completion
 * timeout (and was retried) shows up here (see LOG_CHUNK) */
static int log_read(uint8_t reg, uint8_t *dst, uint32_t n)
{
    uint64_t a = time_us();
    int ok = imu_read(reg, dst, n);
    uint32_t us = (uint32_t)(time_us() - a);
    if (us > D.max_i2c_us) { D.max_i2c_us = us; D.max_i2c_reg = reg; D.max_i2c_len = n; }
    if (us > I2C_SLOW_US) { D.i2c_slow++; diag4(DE_I2C, a, reg, (int32_t)n, (int32_t)(us / 1000u), ok); }
    return ok;
}

static uint32_t log_reg(uint8_t reg) { uint8_t v = 0; return log_read(reg, &v, 1) ? v : 0x100; }

/* The shared cache service (0x10035AAC, svc 6) on whole 64-byte lines: op 1 cleans
 * (writes back; the research save does it before every stock file write), op 2
 * invalidates (the stock stream reader 0x1058401A does it on memory another side
 * filled, before reading it). */
#define CACHE_CLEAN 1u
#define CACHE_INVALIDATE 2u
static void cache_op(const void *p, uint32_t n, uint32_t op)
{
    volatile uint32_t *smp = (volatile uint32_t *)0xC2ABC8B8u;
    if (smp[0] != 1 || *(volatile uint32_t *)0xC18EB038u != 2 || smp[5] != 3 || smp[1] != 1 ||
        *(volatile uint32_t *)0xC2A1C7F0u != 0x100527A8u || !n)
        return;
    uint32_t a = (uint32_t)p & ~63u;
    n += (uint32_t)p - a;
    if (RANGE_SERVICE(a, n, op, 2) <= 0) return;
    __asm__ volatile("dsb" ::: "memory");
}

static void log_clean(const void *p, uint32_t n) { cache_op(p, n, CACHE_CLEAN); }

static int f_write(int32_t fd, const void *buf, uint32_t n)
{
    uint32_t done = 0;
    log_clean(buf, n);
    return ZF_WRITE(fd, (void *)buf, n, &done) == 0 && done == n;
}

/* Reads arrive by DMA and the stock file service does no cache maintenance for them
 * (camera, DSC_8157: cache lines the CPU had written into the read buffer were
 * later written back over what was read: the first sample of every 32 KB chunk). So a
 * read goes only into our own pool memory on whole lines: cleaned first (nothing
 * dirty left there to be written back over it), invalidated after (the CPU then sees
 * what was read). Short reads for the stack go through L.rd and are copied out. */
#define RD_BYTES 64u
static int f_read(int32_t fd, void *buf, uint32_t n)
{
    uint32_t done = 0;
    uint8_t *dst = (uint8_t *)buf;
    int own = L.buf && dst >= L.buf && dst + n <= L.buf + LOG_BUF;
    if (!own) {
        if (n > RD_BYTES || !L.rd) return 0;
        dst = L.rd;
    }
    cache_op(dst, n, CACHE_CLEAN);
    int ok = ZF_READ(fd, dst, n, &done) >= 0 && done == n;
    cache_op(dst, n, CACHE_INVALIDATE);
    if (ok && !own)
        for (uint32_t i = 0; i < n; i++) ((uint8_t *)buf)[i] = dst[i];
    return ok;
}

static int f_seek(int32_t fd, uint64_t off)
{
    uint64_t pos = ~0ull;
    return ZF_SEEK(fd, 0, off, 0, &pos) != 0 && pos == off;
}

static int f_at(int32_t fd, uint64_t off, void *buf, uint32_t n, int wr)
{
    return f_seek(fd, off) && (wr ? f_write(fd, buf, n) : f_read(fd, buf, n));
}

/* 1 = written (or nothing to write); 0 = the card refused it: the temporary file
 * is closed and the clip gets no track. */
static int log_flush(void)
{
    uint32_t n = L.used;
    if (!n || L.fd < 0) { L.used = 0; return 1; }
    uint64_t t1 = time_us();
    int ok = f_write(L.fd, L.buf, n);
    uint32_t wr = (uint32_t)(time_us() - t1);
    D.writes++;
    if (wr > D.max_write_us) { D.max_write_us = wr; D.max_write_at = diag_t(t1); }
    if (wr > DIAG_WRITE_US) diag(DE_WRITE, t1, (int32_t)(wr / 1000u), 0);
    L.used = 0; L.writes++;
    if (ok) { L.bytes += n; return 1; }
    L.fails++;
    ZF_CLOSE(L.fd); L.fd = -1;
    return 0;
}

/* ---- protobuf (proto3 wire format), into a slot ---------------------------------- */
static uint8_t *pb_var(uint8_t *p, uint32_t v)
{
    while (v >= 0x80u) { *p++ = (uint8_t)(v | 0x80u); v >>= 7; }
    *p++ = (uint8_t)v;
    return p;
}

static uint8_t *pb_u32(uint8_t *p, uint32_t n, uint32_t v) { return pb_var(pb_var(p, n << 3), v); }

static uint8_t *pb_f32(uint8_t *p, uint32_t n, float v)
{
    union { float f; uint32_t u; } x;
    x.f = v;
    p = pb_var(p, n << 3 | 5u);
    for (int i = 0; i < 4; i++) *p++ = (uint8_t)(x.u >> (8 * i));
    return p;
}

static uint8_t *pb_f64(uint8_t *p, uint32_t n, double v)
{
    union { double d; uint32_t u[2]; } x;
    x.d = v;
    p = pb_var(p, n << 3 | 1u);
    for (int i = 0; i < 8; i++) *p++ = (uint8_t)(x.u[i >> 2] >> (8 * (i & 3)));
    return p;
}

static uint8_t *pb_str(uint8_t *p, uint32_t n, const char *s)
{
    uint32_t len = 0;
    while (s[len]) len++;
    p = pb_var(pb_var(p, n << 3 | 2u), len);
    for (uint32_t i = 0; i < len; i++) *p++ = (uint8_t)s[i];
    return p;
}

/* a nested message: its tag and a 2-byte length (a varint readers accept), filled by pb_end */
static uint8_t *pb_open(uint8_t *p, uint32_t n) { return pb_var(p, n << 3 | 2u) + 2; }

static void pb_end(uint8_t *body, uint8_t *end)
{
    uint32_t len = (uint32_t)(end - body);
    body[-2] = (uint8_t)(len | 0x80u); body[-1] = (uint8_t)(len >> 7);
}

/* The sample of video frame k (0-based) at slot size c->slot: its first / last row's
 * readout (start, start + readout; µs from the clip's first frame; Gyroflow takes
 * start + readout / 2 - exposure / 2 as the centre), number, exposure time (µs; 0
 * unknown: not written), crop,
 * focal length (0.1 mm; unknown: no LensData) and the IMU samples win[0..nwin) (gyro
 * in deg/s minus the clip bias, accel in m/s2, times from base), as many as fit.
 * Frame 0 also has the Header. The rest of the slot is an unknown bytes field (100),
 * which readers skip. Returns the samples written. */
static uint32_t build_slot(uint8_t *s, const struct cfg *c, uint32_t k, double start, uint32_t focal,
                           uint32_t exp_us, const struct imus *win, uint32_t nwin, uint64_t base)
{
    uint8_t *p = s, *e = s + c->slot - 3, *f, *b;
    p = pb_str(p, 1, "GyroflowProtobuf");
    p = pb_u32(p, 2, 1);
    if (k == 0) {
        uint8_t *h = pb_open(p, 3);
        b = pb_open(h, 1);
        p = pb_str(b, 1, "Nikon"); p = pb_str(p, 2, "Z 30"); p = pb_str(p, 4, "C1.20 Wonder Lantern");
        p = pb_u32(p, 7, PITCH_NM); p = pb_u32(p, 8, PITCH_NM);
        p = pb_u32(p, 9, SENSOR_W); p = pb_u32(p, 10, SENSOR_H);
        p = pb_f32(p, 11, 1.53f); p = pb_str(p, 13, "XYZ");
        pb_end(b, p);
        b = pb_open(p, 2);
        p = pb_u32(b, 1, c->width); p = pb_u32(p, 2, c->height);
        p = pb_f64(p, 3, (double)c->nf * c->cap_us);                  /* real time (slow motion) */
        p = pb_f32(p, 4, (float)(1000000.0 / c->cap_us)); p = pb_f32(p, 5, (float)(1000000.0 / c->cap_us));
        p = pb_f32(p, 6, (float)c->vts / (float)c->vdelta);
        p = pb_u32(p, 8, c->imu_hz);
        p = pb_f64(p, 11, (double)c->readout_us);
        pb_end(b, p);
        pb_end(h, p);
    }
    f = pb_open(p, 4);
    p = pb_f64(f, 1, start);
    p = pb_f64(p, 2, start + (double)c->readout_us);
    p = pb_u32(p, 3, k + 1u);
    if (exp_us) p = pb_f64(p, 5, (double)exp_us);
    int og = IS_OG(c->width, c->height);
    p = pb_f32(p, 12, og ? OG_CROP_X : 0.0f); p = pb_f32(p, 13, og ? OG_CROP_Y : CROP_Y);
    p = pb_f32(p, 14, og ? OG_CROP_W : CROP_W); p = pb_f32(p, 15, og ? OG_CROP_H : CROP_H);
    if (focal) {
        b = pb_open(p, 16);
        p = pb_f32(b, 2, (float)focal * 0.1f);
        pb_end(b, p);
    }
    uint32_t n = 0;
    for (; n < nwin; n++) {
        if (p + 42 > e) break;                       /* tag 2 + length 1 + 39 bytes each */
        const struct imus *m = &win[n];
        b = pb_var(p, 17u << 3 | 2u);
        p = pb_var(b, 39);
        p = pb_f64(p, 1, (double)(int64_t)(t64(m->lo, m->hi) - base));
        for (int a = 0; a < 3; a++) p = pb_f32(p, 2 + a, (float)(raw_mdps(m->g[a]) - c->bias[a]) * 0.001f);
        for (int a = 0; a < 3; a++) p = pb_f32(p, 5 + a, (float)m->a[a] * c->ascale);
    }
    pb_end(f, p);
    uint32_t r = (uint32_t)(s + c->slot - p);           /* >= 3 */
    p = pb_var(p, 100u << 3 | 2u);
    if (r - 3u < 128u) { *p++ = (uint8_t)(r - 3u); r -= 3u; }
    else { *p++ = (uint8_t)((r - 4u) | 0x80u); *p++ = (uint8_t)((r - 4u) >> 7); r -= 4u; }
    while (r--) *p++ = 0;
    return n;
}

/* The centre row's readout, µs after the stock frame time: one capture period + a
 * delay per frame size. The per-mode constants Gyroflow's own sync gave before the
 * exposure was written (2026-11-22, 4K 42 ms at 1/50 s; 1080p 35 ms at 30p, 1/50 s,
 * 22 ms at 60p, 1/100 s, 17 ms at 120p, 1/200 s) are this minus half their exposure:
 * 4K 33.4 + 18.6 - 10, 1080p 33.4 + 11.6 - 10, 16.7 + 10.3 - 5, 8.3 + 11.2 - 2.5;
 * the optical-flow offsets of 39 clips (24-120 fps, 1/250-1/25 s) agree. */
static uint32_t readout_centre(uint32_t width, double period_us)
{
    return (uint32_t)(period_us + (double)(IS_4K(width) ? READ_DELAY_4K : READ_DELAY_1080));
}

/* META_TV -> µs (1e6 * 2^(-tv / 192)); 0 for 0 */
static uint32_t tv_us(uint32_t tv)
{
    if (!tv || tv > TV_MAX) return 0;
    uint32_t q = tv / 192u;
    double x = (double)(tv % 192u) * (0.6931471805599453 / 192.0), e = 1.0, t = 1.0;
    for (int i = 1; i <= 9; i++) { t *= -x / (double)i; e += t; }   /* e^-x, x < ln 2 */
    return (uint32_t)(1000000.0 * e / (double)(1u << q) + 0.5);
}

/* One record into the buffer (written to the temporary file at the tick's end) */
static void raw_put(uint32_t lo, uint32_t hi, const int16_t v[6])
{
    if (!L.buf || L.used + RAW_BYTES > LOG_BUF) { L.raw_drops++; return; }
    struct raw *w = (struct raw *)(L.buf + L.used);
    w->lo = lo; w->hi = hi;
    for (int i = 0; i < 6; i++) w->v[i] = v[i];
    L.used += RAW_BYTES;
}

/* The frame hook's counted frames since the last tick: the clip's. Their first and
 * last are what the embed times the frames by; a focal length or exposure change is
 * a record. */
static void frames_take(void)
{
    if (!FR.ring) return;
    uint32_t h = FR.head;
    __asm__ volatile("dmb" ::: "memory");
    if (h - FR.tail > FR_RING) { FR.drops += h - FR.tail - FR_RING; FR.tail = h - FR_RING; }
    for (; FR.tail != h; FR.tail++) {
        const struct fr *e = &FR.ring[FR.tail & (FR_RING - 1u)];
        uint32_t lo = e->lo, hi = e->hi, n = e->n, focal = e->focal, tv = e->tv;
        uint64_t ts = t64(lo, hi);
        if (!L.open || !n) continue;
        if (L.frames_in && (n <= L.n_last || ts <= L.t_last)) continue;     /* another recording's */
        if (!L.frames_in) {
            L.n_first = n; L.t_first = ts; L.focal_first = focal;
            L.focal_min = L.focal_max = focal;
            L.tv_first = L.tv_min = L.tv_max = tv;
        }
        if (focal < L.focal_min) L.focal_min = focal;
        if (focal > L.focal_max) L.focal_max = focal;
        if (tv < L.tv_min) L.tv_min = tv;
        if (tv > L.tv_max) L.tv_max = tv;
        L.n_last = n; L.t_last = ts; L.frames_in++;
        if (focal != L.focal_cur || tv != L.tv_cur) {
            int16_t v[6] = { (int16_t)focal, (int16_t)tv, 0, 0, 0, 0 };
            if (L.focal_cur != 0xFFFFu && focal != L.focal_cur) L.focal_changes++;
            if (L.tv_cur != 0xFFFFu && tv != L.tv_cur) L.tv_changes++;
            L.focal_cur = focal; L.tv_cur = tv;
            raw_put(lo, hi | RAW_LENS, v);
        }
    }
}

static void use_bias(const int32_t b[3], uint32_t src)
{
    for (int i = 0; i < 3; i++) L.bias[i] = b[i];
    L.bias_src = src;
    L.cal = 0;
}

/* A calibration window ended (or the clip / the sample ring did): choose the
 * bias if the rules above allow it now. force: choose whatever is best now. */
static void cal_window(int force)
{
    uint32_t n = L.cal_n;
    /* the module's own bias only if it can be trusted, the test gz_keep saves by:
     * loaded from the card, or a still calibration (spread <= 2 deg/s) */
    int trusted = G.biased && (P.loaded || G.cal_var_x100 <= 400);
    int32_t tb[3] = { 0, 0, 0 };
    if (trusted) for (int i = 0; i < 3; i++) tb[i] = mdps(G.bias[i]);
    if (n >= CAL_MIN_N) {
        int still = 1; double vmax = 0; int32_t m[3];
        for (int i = 0; i < 3; i++) {
            int64_t s1 = L.cal_sum[i], q = (int64_t)n * L.cal_sq[i] - s1 * s1;   /* n^2 * variance, LSB^2 */
            if (q > (int64_t)CAL_STILL_LSB2 * n * n) still = 0;
            double v = (double)q / ((double)n * n);
            if (v > vmax) vmax = v;
            int64_t num = s1 * 2000;                                            /* mean in mdps, rounded */
            int64_t den = (int64_t)n * 131;
            m[i] = (int32_t)((num >= 0 ? num + den / 2 : num - den / 2) / den);
            if (trusted && (m[i] - tb[i] > CAL_AGREE_MDPS || tb[i] - m[i] > CAL_AGREE_MDPS)) still = 0;
        }
        L.cal_wins++;
        if (still) { use_bias(m, SRC_CLIP_STILL); return; }
        if (!L.have_best || vmax < L.best_var) {
            L.have_best = 1; L.best_var = vmax;
            for (int i = 0; i < 3; i++) L.best_mdps[i] = m[i];
        }
    }
    if (trusted && (L.cal_wins || force)) {
        use_bias(tb, P.loaded ? SRC_CARD : SRC_SESSION);
        return;
    }
    if (L.cal_wins >= CAL_WINS || force) {
        int32_t zero[3] = { 0, 0, 0 };
        if (L.have_best) use_bias(L.best_mdps, SRC_CLIP_MOVING);
        else use_bias(zero, SRC_NONE);
        return;
    }
    L.cal_n = 0;                                            /* next window */
    for (int i = 0; i < 3; i++) { L.cal_sum[i] = 0; L.cal_sq[i] = 0; }
}

/* ---- the embed: the clip as the stock writer left it ------------------------------ */
static uint32_t be32(const uint8_t *p) { return (uint32_t)p[0] << 24 | (uint32_t)p[1] << 16 | (uint32_t)p[2] << 8 | p[3]; }
static uint8_t *wbe32(uint8_t *p, uint32_t v)
{
    p[0] = (uint8_t)(v >> 24); p[1] = (uint8_t)(v >> 16); p[2] = (uint8_t)(v >> 8); p[3] = (uint8_t)v;
    return p + 4;
}
#define FOURCC(a, b, c, d) ((uint32_t)(a) << 24 | (uint32_t)(b) << 16 | (uint32_t)(c) << 8 | (uint32_t)(d))

/* the box at off: its size and type (64-bit sizes too) */
static int box_at(int32_t fd, uint64_t off, uint64_t *size, uint32_t *type, uint32_t *hs)
{
    uint8_t h[16];
    if (!f_at(fd, off, h, 8, 0)) return 0;
    uint64_t s = be32(h);
    *type = be32(h + 4); *hs = 8;
    if (s == 1u) {
        if (!f_read(fd, h + 8, 8)) return 0;
        s = (uint64_t)be32(h + 8) << 32 | be32(h + 12); *hs = 16;
    }
    if (s < *hs) return 0;
    *size = s;
    return 1;
}

/* the first child of type in [from, to) */
static int child(int32_t fd, uint64_t from, uint64_t to, uint32_t type, uint64_t *off, uint64_t *size)
{
    for (uint64_t at = from; at + 8u <= to;) {
        uint64_t s; uint32_t t, hs;
        if (!box_at(fd, at, &s, &t, &hs) || s > to - at) return 0;
        if (t == type) { *off = at; *size = s; return 1; }
        at += s;
    }
    return 0;
}

/* the video track's frame count, timescale and frame duration (stsz, mdhd, stts) */
static int video_track(int32_t fd, uint64_t moov, uint64_t moov_size)
{
    for (uint64_t at = moov + 8u; at + 8u <= moov + moov_size;) {
        uint64_t s, md, mds, o, os, st, sts; uint32_t t, hs;
        uint8_t b[24];
        if (!box_at(fd, at, &s, &t, &hs) || s > moov + moov_size - at) return 0;
        if (t == FOURCC('t', 'r', 'a', 'k') && child(fd, at + 8u, at + s, FOURCC('m', 'd', 'i', 'a'), &md, &mds) &&
            child(fd, md + 8u, md + mds, FOURCC('h', 'd', 'l', 'r'), &o, &os) && f_at(fd, o, b, 20, 0) &&
            be32(b + 16) == FOURCC('v', 'i', 'd', 'e')) {
            /* the frame size (the recorder's width field read at the clip's end said
             * 1920 for 4K too, camera DSC_8178 / 8180 / 8192: C and readout were 1080p's) */
            if (child(fd, at + 8u, at + s, FOURCC('t', 'k', 'h', 'd'), &o, &os) && f_at(fd, o + 8u, b, 4, 0)) {
                uint64_t wo = o + (b[0] == 1u ? 96u : 84u);
                if (wo + 8u <= o + os && f_at(fd, wo, b, 8, 0)) {
                    uint32_t w = be32(b) >> 16, h = be32(b + 4) >> 16;
                    if (w >= 640u && w <= 8192u && h >= 360u && h <= 8192u) { E.c.width = w; E.c.height = h; }
                }
            }
            if (!child(fd, md + 8u, md + mds, FOURCC('m', 'd', 'h', 'd'), &o, &os) || !f_at(fd, o, b, 24, 0) || b[8] != 0)
                return 0;
            E.vts = be32(b + 20);
            if (!child(fd, md + 8u, md + mds, FOURCC('m', 'i', 'n', 'f'), &o, &os) ||
                !child(fd, o + 8u, o + os, FOURCC('s', 't', 'b', 'l'), &st, &sts)) return 0;
            if (!child(fd, st + 8u, st + sts, FOURCC('s', 't', 't', 's'), &o, &os) || !f_at(fd, o, b, 24, 0) || !be32(b + 12))
                return 0;
            E.vdelta = be32(b + 20);
            if (!child(fd, st + 8u, st + sts, FOURCC('s', 't', 's', 'z'), &o, &os) || !f_at(fd, o, b, 20, 0)) return 0;
            E.nf = be32(b + 16);
            return E.vts && E.vdelta && E.nf;
        }
        at += s;
    }
    return 0;
}

/* the trak of the gyro track: meta handler, 'gpmd' samples of one size, one chunk */
static uint32_t build_trak(uint8_t *b, uint32_t id, uint32_t movie_dur, uint64_t data_off)
{
    uint8_t *p = b, *trak, *mdia, *minf, *stbl;
    uint32_t n = E.nf;
#define OPEN(var, a, b_, c_, d_) (var = p, p = wbe32(wbe32(p, 0), FOURCC(a, b_, c_, d_)))
#define CLOSE(var) wbe32(var, (uint32_t)(p - var))
    OPEN(trak, 't', 'r', 'a', 'k');
    {
        uint8_t *t; OPEN(t, 't', 'k', 'h', 'd');
        p = wbe32(p, 0); p = wbe32(p, 0); p = wbe32(p, 0); p = wbe32(p, id); p = wbe32(p, 0); p = wbe32(p, movie_dur);
        p = wbe32(p, 0); p = wbe32(p, 0); p = wbe32(p, 0); p = wbe32(p, 0);
        p = wbe32(p, 0x10000); p = wbe32(p, 0); p = wbe32(p, 0); p = wbe32(p, 0); p = wbe32(p, 0x10000);
        p = wbe32(p, 0); p = wbe32(p, 0); p = wbe32(p, 0); p = wbe32(p, 0x40000000);
        p = wbe32(p, 0); p = wbe32(p, 0);
        CLOSE(t);
    }
    OPEN(mdia, 'm', 'd', 'i', 'a');
    {
        uint8_t *t; OPEN(t, 'm', 'd', 'h', 'd');
        p = wbe32(p, 0); p = wbe32(p, 0); p = wbe32(p, 0); p = wbe32(p, E.vts); p = wbe32(p, n * E.vdelta);
        p = wbe32(p, 0x55C40000u);
        CLOSE(t);
        OPEN(t, 'h', 'd', 'l', 'r');
        p = wbe32(p, 0); p = wbe32(p, 0); p = wbe32(p, FOURCC('m', 'e', 't', 'a'));
        p = wbe32(p, 0); p = wbe32(p, 0); p = wbe32(p, 0);
        {
            const char *nm = "GyroflowTelemetry";
            do *p++ = (uint8_t)*nm; while (*nm++);
        }
        CLOSE(t);
    }
    OPEN(minf, 'm', 'i', 'n', 'f');
    {
        uint8_t *t, *u; OPEN(t, 'n', 'm', 'h', 'd'); p = wbe32(p, 0); CLOSE(t);
        OPEN(t, 'd', 'i', 'n', 'f');
        OPEN(u, 'd', 'r', 'e', 'f'); p = wbe32(p, 0); p = wbe32(p, 1);
        { uint8_t *v; OPEN(v, 'u', 'r', 'l', ' '); p = wbe32(p, 1); CLOSE(v); }
        CLOSE(u); CLOSE(t);
    }
    OPEN(stbl, 's', 't', 'b', 'l');
    {
        uint8_t *t, *u;
        OPEN(t, 's', 't', 's', 'd'); p = wbe32(p, 0); p = wbe32(p, 1);
        OPEN(u, 'g', 'p', 'm', 'd'); p = wbe32(p, 0); p = wbe32(p, 1); CLOSE(u);   /* 6 reserved, data ref 1 */
        CLOSE(t);
        OPEN(t, 's', 't', 't', 's'); p = wbe32(p, 0); p = wbe32(p, 1); p = wbe32(p, n); p = wbe32(p, E.vdelta); CLOSE(t);
        OPEN(t, 's', 't', 's', 'c'); p = wbe32(p, 0); p = wbe32(p, 1); p = wbe32(p, 1); p = wbe32(p, n); p = wbe32(p, 1);
        CLOSE(t);
        OPEN(t, 's', 't', 's', 'z'); p = wbe32(p, 0); p = wbe32(p, E.c.slot); p = wbe32(p, n); CLOSE(t);
        OPEN(t, 'c', 'o', '6', '4'); p = wbe32(p, 0); p = wbe32(p, 1);
        p = wbe32(p, (uint32_t)(data_off >> 32)); p = wbe32(p, (uint32_t)data_off); CLOSE(t);
    }
    CLOSE(stbl); CLOSE(minf); CLOSE(mdia); CLOSE(trak);
#undef OPEN
#undef CLOSE
    return (uint32_t)(p - b);
}

/* The temporary file, record by record (into L.buf + RBUF_AT) */
struct rdr { int32_t fd; uint64_t left; uint32_t pos, len; };
static int raw_next(struct rdr *d, struct raw *out)
{
    if (d->pos == d->len) {
        if (!d->left) return 0;
        uint32_t n = d->left > RBUF_BYTES ? RBUF_BYTES : (uint32_t)d->left;
        if (!f_read(d->fd, L.buf + RBUF_AT, n)) { d->left = 0; return 0; }
        d->left -= n; d->len = n; d->pos = 0;
    }
    const struct raw *r = (const struct raw *)(L.buf + RBUF_AT + d->pos);
    *out = *r;
    d->pos += RAW_BYTES;
    return 1;
}

/* The clip's FocalLength tag (NCTG 0x0110920A) in 0.1 mm and ExposureTime tag (NCTG
 * 0x0110829A) in µs, both rational, the first frame's; 0 when there is none.
 * moov / udta / NCDT / NCTG: entries of tag (32 bits), type and count (16 bits each),
 * then the data. Reads into L.buf. */
static void nctg_tags(int32_t fd, uint64_t moov, uint64_t moov_size, uint32_t *focal, uint32_t *exp_us)
{
    uint64_t u, us, n, ns, g, gs;
    *focal = *exp_us = 0;
    if (!child(fd, moov + 8u, moov + moov_size, FOURCC('u', 'd', 't', 'a'), &u, &us) ||
        !child(fd, u + 8u, u + us, FOURCC('N', 'C', 'D', 'T'), &n, &ns) ||
        !child(fd, n + 8u, n + ns, FOURCC('N', 'C', 'T', 'G'), &g, &gs) || gs < 16u) return;
    uint32_t len = gs > RBUF_AT ? RBUF_AT : (uint32_t)gs;
    uint8_t *b = L.buf;
    if (!f_at(fd, g, b, len, 0)) return;
    for (uint32_t at = 8u; at + 8u <= len;) {
        uint32_t tag = be32(b + at), type = (uint32_t)b[at + 4] << 8 | b[at + 5], cnt = (uint32_t)b[at + 6] << 8 | b[at + 7];
        uint32_t unit = type == 3u || type == 8u ? 2u : type == 4u || type == 9u ? 4u : type == 5u || type == 10u ? 8u : 1u;
        if ((tag == NCTG_FOCAL || tag == NCTG_EXPOSURE) && type == 5u && cnt && at + 16u <= len) {
            uint32_t num = be32(b + at + 8), den = be32(b + at + 12);
            if (tag == NCTG_FOCAL) {
                uint32_t f = den && num <= 0x01000000u ? num * 10u / den : 0u;
                *focal = f >= 10u && f <= 20000u ? f : 0u;
            } else {
                double e = den ? (double)num * 1000000.0 / (double)den : 0.0;
                *exp_us = e >= 15.0 && e <= 2000000.0 ? (uint32_t)(e + 0.5) : 0u;
            }
        }
        at += 8u + unit * cnt;
    }
}

/* Is the camera recording a clip (the stock writer has a file open)? */
static int movfs_recording(void)
{
    uint32_t s = *MOVFS_HOLDER;
    if (s < 0xC0000000u || s >= 0xD0000000u || (s & 3u)) return 0;
    uint32_t n = *(volatile uint32_t *)s;
    return n >= 1u && n <= MOVFS_IDS;
}

/* A write to the clip; E.end follows the bytes that reached it, those of a write cut
 * short included */
static int m_write(int32_t fd, const void *buf, uint32_t n)
{
    uint32_t done = 0;
    log_clean(buf, n);
    int ok = ZF_WRITE(fd, (void *)buf, n, &done) == 0 && done == n;
    E.end += done <= n ? done : 0u;
    return ok;
}

/* A write to the clip failed part way (the card is full, or fails): the close would
 * record a file that ends inside the track's mdat, its header claiming bytes that are
 * not there. What reached the file behind the stock part becomes one free box instead,
 * so the boxes end with the file (the camera's player, ffmpeg and mp4parse read it as
 * the stock clip). Only that box's 8-byte header is written, over bytes already in the
 * file: no new cluster, so it goes in on a full card too. The length is the handle's
 * own (seek to the end), else what the writes reported. Fewer than 8 bytes (no room
 * for a box header: the card filled up within the first 8) stay as they are; the
 * camera's player stops at the stock mdat, ffmpeg and mp4parse at a box that does not
 * fit. */
static void embed_abandon(int32_t fd)
{
    uint64_t end = 0;
    if (!ZF_SEEK(fd, 0, 0, 2, &end) || end < E.mov_size || end > E.total) end = E.end;
    uint64_t n = end > E.mov_size ? end - E.mov_size : 0u;
    if (!n) return;
    if (n >= 8u && n <= 0xFFFFFFFFull) {
        uint8_t h[8];
        wbe32(h, (uint32_t)n); wbe32(h + 4, FOURCC('f', 'r', 'e', 'e'));
        if (f_at(fd, E.mov_size, h, 8, 1)) { E.left_free = (uint32_t)n; return; }
    }
    E.left_raw = (uint32_t)n;
}

/* The renamed clip stays byte for byte as the stock writer left it (ftyp, moov,
 * free, mdat); the track goes behind it: an mdat of the samples, then a second moov:
 * the boxes of the first one up to udta (mvhd, the camera's traks; their chunk offsets
 * are absolute) and our trak. PotPlayer takes the last moov: with only our trak in
 * it the clip had no picture and did not open (2026-12-22, DSC_2115; with the
 * camera's traks in it, it plays). The camera's player reads the file with 0x10301510,
 * which stops at the first mdat after moov and never sees them; its moov reader
 * rejects any change to the stock moov (camera, 2026-11-25, imu_embedding_playtest.py
 * and imu_embedding_camreader.py: a box after udta, 0x10301034; a trak whose first
 * hdlr is not vide / soun / tmcd, 0x10300B78), so clips with the trak in the moov did not play in the
 * camera. ffmpeg (and AVFoundation) skip a second moov; mp4parse, which telemetry-
 * parser and Gyroflow read the track with, merges every moov's traks.
 * Both go in before the one close: the stock file system records a file's new length
 * only when it is closed (camera, 2026-11-22: a battery pulled while recording
 * leaves nothing on the card), so power lost before then leaves the stock clip.
 * The samples: one per video frame, video frame k at t1 + k * capture period, its
 * centre row read readout_centre() later; its IMU samples are those of
 * [centre - T/2, centre + T/2) read in order from the temp file.
 * In two steps. embed_start() checks the clip and writes the mdat header;
 * embed_frames() writes the samples and stops at a frame boundary when the camera
 * starts recording another clip (camera, DSC_8194: started during the 3.6 s embed
 * of a 5-minute 4K clip, it had gyro data for its last 0.6 s only); the state stays in
 * E and the clip stays open, and the next call goes on from there.
 * When a write to the clip fails (a full card), embed_abandon() runs before the close,
 * so no broken track is left behind. */
static uint32_t embed_start(void)
{
    if (!E.n_last || !E.n0) return EM_NOFRAMES;
    if (E.temp_fail || !E.raw_bytes) return EM_TEMP;
    int32_t fd = ZF_OPEN(E.mov, ZO_UPDATE, ATTR_ARCHIVE);
    if (fd < 0) return EM_NOFILE;
    int wrote = 0;
    uint32_t r = EM_LAYOUT, t, hs;
    uint64_t size = 0, s, moov = 0, moov_size = 0;
    uint8_t *b = L.buf;
    if (!ZF_SEEK(fd, 0, 0, 2, &size) || size < 64u) goto out;
    E.mov_size = size;
    /* the top level: ftyp first, exactly one moov (a second one: a track already
     * there), boxes up to the file's end */
    if (!box_at(fd, 0, &s, &t, &hs) || t != FOURCC('f', 't', 'y', 'p')) goto out;
    for (uint64_t at = s; at < size; at += s) {
        if (!box_at(fd, at, &s, &t, &hs) || s > size - at) goto out;
        if (t == FOURCC('m', 'o', 'o', 'v')) {
            if (moov || hs != 8u) goto out;
            moov = at; moov_size = s;
        }
    }
    if (!moov) goto out;
    {
        /* mvhd v0: duration at +24, next_track_ID at +104 (read into the buffer: the
         * IMU task's stack is the stock one); read only */
        if (!f_at(fd, moov + 8u, b, 112, 0) || be32(b + 4) != FOURCC('m', 'v', 'h', 'd') || b[8] != 0) goto out;
        E.next_id = be32(b + 104); E.movie_dur = be32(b + 24);
        r = EM_NOVIDEO;
        struct cfg *c = &E.c;
        if (!video_track(fd, moov, moov_size)) goto out;
        c->readout_us = IS_OG(c->width, c->height) ? OG_READOUT_US
                        : IS_4K(c->width) ? 21000u : 9000u;         /* Gyroflow's Z30 readout times */
        /* the capture period */
        uint32_t nd = E.n_last - E.n0 + 1u, ratio = (E.nf + nd / 2u) / nd;
        if (ratio < 1u) ratio = 1u;
        if (ratio > 8u) ratio = 8u;
        double file_us = 1000000.0 * (double)E.vdelta / (double)E.vts;
        double cap = E.disp_us > 0.0 ? E.disp_us / (double)ratio : file_us;
        if (cap < 4000.0 || cap > 50000.0) cap = file_us;
        c->ratio = ratio; c->cap_us = cap; c->nf = E.nf; c->vts = E.vts; c->vdelta = E.vdelta;
        c->c_us = readout_centre(c->width, cap);
        c->slot = cap > 25000.0 ? 640u : cap > 12000.0 ? 512u : 384u;
        /* the focal length: the live one per frame when its first value is the clip's
         * tag (within 0.2 mm), else the tag for the whole clip; the exposure time the
         * same way (within 1/16: a third of a stop is 26 %) */
        nctg_tags(fd, moov, moov_size, &E.tag_focal, &E.tag_exp_us);
        uint32_t live = E.focal0, tag = E.tag_focal, dif = live > tag ? live - tag : tag - live;
        if (live && (!tag || dif <= 2u)) { E.focal_src = FS_LIVE; E.focal = live; }
        else if (tag) { E.focal_src = FS_TAG; E.focal = tag; }
        else { E.focal_src = FS_NONE; E.focal = 0; }
        live = tv_us(E.tv0); tag = E.tag_exp_us; dif = live > tag ? live - tag : tag - live;
        if (live && (!tag || dif <= tag / 16u)) { E.exp_src = FS_LIVE; E.tv = E.tv0; }
        else { E.exp_src = tag ? FS_TAG : FS_NONE; E.tv = 0; }
        E.exp_tv = 0; E.exp_us = 0;
        uint64_t data = (uint64_t)E.nf * c->slot;
        E.data_off = size + 16u;
        E.trak = build_trak(b, E.next_id, E.movie_dur, E.data_off);   /* its size now, written last */
        E.moov_at = moov; E.moov_copy = moov_size - 8u;
        {
            uint64_t u, us;
            if (child(fd, moov + 8u, moov + moov_size, FOURCC('u', 'd', 't', 'a'), &u, &us)) E.moov_copy = u - moov - 8u;
        }
        E.total = size + 16u + data + 8u + E.moov_copy + E.trak;
        r = EM_TOOBIG;
        /* a clip under 4 GB that the track would take over it: FAT32 would refuse
         * (a clip already over 4 GB is on exFAT: camera, DSC_8173, 4.6 GB) */
        if (size <= 0xFFFFFFFFull && E.total > 0xFFFFFFFFull) goto out;
        r = EM_TEMP;                                  /* nothing written before the temp file reads */
        int32_t tfd = ZF_OPEN(E.tmp, ZO_READ, ATTR_ARCHIVE);
        if (tfd < 0) goto out;
        ZF_CLOSE(tfd);
        r = EM_IO;
        uint8_t h[16];
        wbe32(h, 1); wbe32(h + 4, FOURCC('m', 'd', 'a', 't')); wbe32(h + 8, (uint32_t)((16u + data) >> 32));
        wbe32(h + 12, (uint32_t)(16u + data));
        E.end = size; wrote = 1;
        if (!f_seek(fd, size) || !m_write(fd, h, 16)) goto out;
        E.mfd = fd; E.phase = 1;
        E.k = 0; E.have = 0; E.fq_h = E.fq_f = E.fq_t = 0; E.raw_pos = 0; E.rows = E.cut = 0;
        E.lo = E.t1 + (uint64_t)((double)c->c_us - cap / 2.0);
        return EM_OK;
    }
out:
    if (wrote) embed_abandon(fd);
    ZF_CLOSE(fd);
    return r;
}

/* Queued lens records reach the frame due at `due`: the focal length from the
 * record's own frame on, the exposure from the next one (the metadata's exposure is
 * the next frame's); only the values whose source is live */
static void lens_due(uint64_t due, double cap)
{
    while (E.fq_f != E.fq_h && t64(FQ[E.fq_f & (FQ_N - 1u)].lo, FQ[E.fq_f & (FQ_N - 1u)].hi) <= due) {
        if (E.focal_src == FS_LIVE) E.focal = FQ[E.fq_f & (FQ_N - 1u)].focal;
        E.fq_f++;
    }
    uint64_t lag = (uint64_t)cap;
    while (E.fq_t != E.fq_f && t64(FQ[E.fq_t & (FQ_N - 1u)].lo, FQ[E.fq_t & (FQ_N - 1u)].hi) + lag <= due) {
        if (E.exp_src == FS_LIVE) E.tv = FQ[E.fq_t & (FQ_N - 1u)].tv;
        E.fq_t++;
    }
}

/* The queue is full: its oldest record applies now */
static void lens_pop(void)
{
    uint32_t i = E.fq_t & (FQ_N - 1u);
    if (E.fq_f == E.fq_t) {
        if (E.focal_src == FS_LIVE) E.focal = FQ[i].focal;
        E.fq_f++;
    }
    if (E.exp_src == FS_LIVE) E.tv = FQ[i].tv;
    E.fq_t++;
}

static uint32_t embed_frames(int last)
{
    uint8_t *b = L.buf;
    struct cfg *c = &E.c;
    uint32_t r = EM_TEMP, used = 0;
    int writing = 1;                             /* the clip open for update, its track not closed off */
    struct rdr d;
    d.fd = ZF_OPEN(E.tmp, ZO_READ, ATTR_ARCHIVE); d.left = E.raw_bytes - E.raw_pos; d.pos = d.len = 0;
    if (d.fd < 0) goto out;
    if (E.raw_pos) {
        uint64_t pos = 0;
        if (!ZF_SEEK(d.fd, 0, E.raw_pos, 0, &pos) || pos != E.raw_pos) goto out;
    }
    r = EM_IO;
    {
        struct imus *win = (struct imus *)(L.buf + WIN_AT);
        double cap = c->cap_us, half = cap / 2.0, cdel = (double)c->c_us;
        for (uint32_t k = E.k; k < E.nf; k++) {
            uint64_t hi = E.t1 + (uint64_t)(cdel + (double)k * cap + half);
            uint32_t nwin = 0;
            for (;;) {
                if (!E.have) { if (!raw_next(&d, &E.nx)) break; E.have = 1; }
                if (E.nx.hi & RAW_LENS) {
                    if (E.focal_src == FS_LIVE || E.exp_src == FS_LIVE) {
                        if (E.fq_h - E.fq_t == FQ_N) lens_pop();
                        FQ[E.fq_h & (FQ_N - 1u)].lo = E.nx.lo; FQ[E.fq_h & (FQ_N - 1u)].hi = E.nx.hi & ~RAW_LENS;
                        FQ[E.fq_h & (FQ_N - 1u)].focal = (uint16_t)E.nx.v[0];
                        FQ[E.fq_h & (FQ_N - 1u)].tv = (uint16_t)E.nx.v[1]; E.fq_h++;
                    }
                    E.have = 0; continue;
                }
                uint64_t ts = t64(E.nx.lo, E.nx.hi);
                if (ts >= hi) break;
                if (ts >= E.lo) {
                    if (nwin < WIN_MAX) {
                        struct imus *m = &win[nwin++];
                        m->lo = E.nx.lo; m->hi = E.nx.hi;
                        for (int i = 0; i < 3; i++) { m->g[i] = E.nx.v[i]; m->a[i] = E.nx.v[3 + i]; }
                    } else E.cut++;
                }
                E.have = 0;
            }
            /* a focal change belongs to the frames from its own (capture) time on, an
             * exposure change to those from the next */
            lens_due(E.t1 + (uint64_t)((double)k * cap + half), cap);
            /* the exposure: the frame's (live), else the clip's tag */
            uint32_t tv = E.exp_src == FS_LIVE ? E.tv : 0u;
            if (tv != E.exp_tv) { E.exp_tv = tv; E.exp_us = tv_us(tv); }
            uint32_t exp_us = E.exp_us ? E.exp_us : E.tag_exp_us;
            double start = cdel + (double)k * cap - (double)(c->readout_us / 2u);
            uint32_t put = build_slot(b + used, c, k, start, E.focal, exp_us, win, nwin, E.t1);
            E.rows += put; E.cut += nwin - put;
            used += c->slot;
            if (used + c->slot > RBUF_AT) {
                if (!m_write(E.mfd, b, used)) goto out;
                used = 0;
            }
            E.lo = hi;
            /* the camera records another clip: stop here and give the IMU task back (that
             * clip's gyro first); the rest once nothing records */
            if (!last && k + 1u < E.nf && movfs_recording()) {
                if (used && !m_write(E.mfd, b, used)) goto out;
                E.k = k + 1u;
                E.raw_pos = E.raw_bytes - d.left - (d.len - d.pos);
                ZF_CLOSE(d.fd);
                return EM_SUSPENDED;
            }
        }
        ZF_CLOSE(d.fd); d.fd = -1;
        if (used && !m_write(E.mfd, b, used)) goto out;
        /* 2. the second moov: the clip's boxes up to udta, then the trak */
        wbe32(b, 8u + (uint32_t)E.moov_copy + E.trak); wbe32(b + 4, FOURCC('m', 'o', 'o', 'v'));
        if (!m_write(E.mfd, b, 8u)) goto out;
        for (uint64_t at = 0; at < E.moov_copy;) {
            uint32_t n = E.moov_copy - at > RBUF_AT ? RBUF_AT : (uint32_t)(E.moov_copy - at);
            if (!f_at(E.mfd, E.moov_at + 8u + at, b, n, 0)) goto out;
            if (!at) wbe32(b + 104, E.next_id + 1u);             /* mvhd, checked by embed_start() */
            if (!f_seek(E.mfd, E.end) || !m_write(E.mfd, b, n)) goto out;
            at += n;
        }
        build_trak(b, E.next_id, E.movie_dur, E.data_off);
        if (!m_write(E.mfd, b, E.trak)) goto out;
        /* the close records the new length; the file must have kept it */
        ZF_CLOSE(E.mfd); writing = 0;
        E.mfd = ZF_OPEN(E.mov, ZO_READ, ATTR_ARCHIVE);
        uint64_t now_size = 0;
        if (E.mfd < 0 || !ZF_SEEK(E.mfd, 0, 0, 2, &now_size) || now_size != E.total) goto out;
        r = EM_OK;
    }
out:
    if (d.fd >= 0) ZF_CLOSE(d.fd);
    if (E.mfd >= 0) {
        if (writing) embed_abandon(E.mfd);       /* a write failed, or the temp file did */
        ZF_CLOSE(E.mfd);
    }
    E.mfd = -1;
    return r;
}

static uint32_t embed_clip(int last)
{
    if (E.phase == 0) {
        uint32_t r = embed_start();
        if (r != EM_OK) return r;
    }
    return embed_frames(last);
}

static int embed_waiting(void) { return Ep[0].pending || Ep[1].pending; }

/* The older waiting clip first. A clip that is not there yet (the stock writer
 * renames it after closing it) is tried again on the next tick, until its deadline;
 * the temporary file stays on the card unless the track went in (or had nothing). */
static void embed_run(uint64_t now, int last)
{
    Ecur = Ep[En ^ 1u].pending ? &Ep[En ^ 1u] : &Ep[En];
    if (!E.pending) return;
    uint64_t t1 = time_us();
    uint32_t r = embed_clip(last);
    E.ms += (uint32_t)((time_us() - t1) / 1000u);
    if (r == EM_SUSPENDED) { E.suspends++; return; }
    if (r == EM_NOFILE && !last && now < E.deadline) { E.tries++; return; }
    E.result = r; E.pending = 0; E.phase = 0;
    if (r == EM_OK || r == EM_NOFRAMES) ZF_REMOVE(E.tmp);
}

/* "event,a_name,%a,..." pieces (a switch of literals, not a pointer table: the
 * payload has no data relocations) */
static const char *pick(int which, const char *n0, const char *n1, const char *n2, const char *n3, const char *n4)
{
    return which == 0 ? n0 : which == 1 ? n1 : which == 2 ? n2 : which == 3 ? n3 : n4;
}

static const char *diag_name(uint32_t type, int which)
{
    switch (type) {
    case DE_GAP:      return pick(which, "gap", "ms", "samples_after", 0, 0);
    case DE_STALL:    return pick(which, "stall", "tick_ms", "outside_ms", 0, 0);
    case DE_OVERFLOW: return pick(which, "fifo_overflow", "bytes", 0, 0, 0);
    case DE_DESYNC:   return pick(which, "fifo_desync", "offset", "header", 0, 0);
    case DE_CNTFAIL:  return pick(which, "count_read_fail", 0, 0, 0, 0);
    case DE_DATAFAIL: return pick(which, "data_read_fail", "got", "want", 0, 0);
    case DE_WRITE:    return pick(which, "card_write", "write_ms", 0, 0, 0);
    case DE_STOCK:    return pick(which, "stock_read_fail", 0, 0, 0, 0);
    case DE_RECONF:   return pick(which, "gyro_setup_changed", "pwr_gcfg_fifo_fifo1", "expected", 0, 0);
    case DE_AFTER:    return pick(which, "after_stall", "fifo_bytes", "valid", "clock_err_us", 0);
    case DE_CLAMP:    return pick(which, "overlap", "us", "valid", "fifo_bytes", "after_stall");
    case DE_I2C:      return pick(which, "i2c_slow", "reg", "len", "ms", "ok");
    default:          return which ? 0 : "?";
    }
}

static const char *embed_name(uint32_t r)
{
    switch (r) {
    case EM_OK: return "ok";
    case EM_PENDING: return "pending";
    case EM_NOFILE: return "clip_not_found";
    case EM_LAYOUT: return "not_ftyp_moov_mdat";
    case EM_NOVIDEO: return "no_video_track";
    case EM_TOOBIG: return "over_4GB";
    case EM_IO: return "write_failed";
    case EM_NOFRAMES: return "no_frames";
    case EM_TEMP: return "temp_file";
    case EM_SUSPENDED: return "pending";
    default: return "none";
    }
}

static const char *t1_name(uint32_t s)
{
    return s == T1_FRAME ? "frame1" : s == T1_COPY ? "first_frame_copy" : s == T1_BACK ? "extrapolated" :
           s == T1_SPLIT ? "split_part" : "none";
}

/* A file in the card's root named after the clip E.mov describes: head + its name
 * without folder and extension + ext, e.g. A:\WL-GLOG-DSC_8158.TXT (one per
 * clip, kept). */
static void clip_file(char *dst, const char *head, const char *ext)
{
    const char *m = E.mov, *base = m, *dot = 0;
    for (const char *q = m; *q; q++) {
        if (*q == '\\') { base = q + 1; dot = 0; }
        else if (*q == '.') dot = q;
    }
    char *d = put_str(dst, head);
    for (const char *q = base; *q && q != dot && d < dst + 30; q++) *d++ = *q;
    d = put_str(d, ext);
    *d = 0;
}

/* A:\WL-GLOG-DSC_nnnn.TXT, the diagnostics of the clip that just ended. */
static void diag_report(void)
{
    char path[48];
    char *p = (char *)L.buf;
    D.report = 0;
    if (!p) return;
    Ecur = &Ep[En];
    clip_file(path, "A:\\WL-GLOG-", ".TXT");
    p = put_str(p, "WL-GLOG 3\nclip,"); p = put_str(p, E.mov);
    p = put_str(p, "\nembed,"); p = put_str(p, embed_name(E.pending ? EM_PENDING : E.result));
    p = put_str(p, ",tries,"); p = put_dec(p, E.tries);
    p = put_str(p, ",ms,"); p = put_dec(p, E.ms);
    p = put_str(p, ",video_frames,"); p = put_dec(p, E.nf);
    p = put_str(p, ",per_counted,"); p = put_dec(p, E.c.ratio);
    p = put_str(p, ",slot_bytes,"); p = put_dec(p, E.c.slot);
    p = put_str(p, ",trak_bytes,"); p = put_dec(p, E.trak);
    p = put_str(p, ",clip_kb,"); p = put_dec(p, (uint32_t)(E.mov_size >> 10));
    p = put_str(p, ",imu_rows,"); p = put_dec(p, E.rows);
    p = put_str(p, ",cut,"); p = put_dec(p, E.cut);
    p = put_str(p, ",suspends,"); p = put_dec(p, E.suspends);
    p = put_str(p, ",left_free,"); p = put_dec(p, E.left_free);
    p = put_str(p, ",left_raw,"); p = put_dec(p, E.left_raw);
    if (Ep[En ^ 1u].mov[0]) {
        p = put_str(p, "\nprevious,"); p = put_str(p, Ep[En ^ 1u].mov); *p++ = ',';
        p = put_str(p, embed_name(Ep[En ^ 1u].pending ? EM_PENDING : Ep[En ^ 1u].result));
    }
    p = put_str(p, "\nframes,counted,"); p = put_dec(p, L.frames_in);
    p = put_str(p, ",first_n,"); p = put_dec(p, L.n_first);
    p = put_str(p, ",last_n,"); p = put_dec(p, L.n_last);
    p = put_str(p, ",counted_us,"); p = put_dec(p, (uint32_t)E.disp_us);
    p = put_str(p, ",capture_us,"); p = put_dec(p, (uint32_t)E.c.cap_us);
    p = put_str(p, ",c_us,"); p = put_dec(p, E.c.c_us);
    p = put_str(p, ",width,"); p = put_dec(p, E.c.width);
    p = put_str(p, ",first_time,"); p = put_str(p, t1_name(E.t1_src));
    p = put_str(p, ",hook_drops,"); p = put_dec(p, FR.drops);
    p = put_str(p, "\nfocal,live_first_mm,"); p = put_tenths(p, L.focal_first);
    p = put_str(p, ",live_min_mm,"); p = put_tenths(p, L.focal_min);
    p = put_str(p, ",live_max_mm,"); p = put_tenths(p, L.focal_max);
    p = put_str(p, ",live_changes,"); p = put_dec(p, L.focal_changes);
    p = put_str(p, ",tag_mm,"); p = put_tenths(p, E.tag_focal);
    p = put_str(p, ",used,"); p = put_str(p, E.focal_src == FS_LIVE ? "live" : E.focal_src == FS_TAG ? "tag" : "none");
    p = put_str(p, "\nexposure,live_first_us,"); p = put_dec(p, tv_us(L.tv_first));
    p = put_str(p, ",live_min_us,"); p = put_dec(p, tv_us(L.tv_max));
    p = put_str(p, ",live_max_us,"); p = put_dec(p, tv_us(L.tv_min));
    p = put_str(p, ",live_changes,"); p = put_dec(p, L.tv_changes);
    p = put_str(p, ",tag_us,"); p = put_dec(p, E.tag_exp_us);
    p = put_str(p, ",used,"); p = put_str(p, E.exp_src == FS_LIVE ? "live" : E.exp_src == FS_TAG ? "tag" : "none");
    p = put_str(p, "\nimu,rate_hz,"); p = put_dec(p, E.c.imu_hz);
    p = put_str(p, ",raw_drops,"); p = put_dec(p, L.raw_drops);
    p = put_str(p, ",bias_mdps,"); p = put_int(p, E.c.bias[0]); *p++ = ' ';
    p = put_int(p, E.c.bias[1]); *p++ = ' '; p = put_int(p, E.c.bias[2]);
    p = put_str(p, ",bias_source,"); p = put_dec(p, L.bias_src);
    p = put_str(p, "\ntemp,bytes,"); p = put_dec(p, L.bytes);
    p = put_str(p, ",write_fails,"); p = put_dec(p, L.fails);
    p = put_str(p, "\nimu_ticks,"); p = put_dec(p, D.ticks);
    p = put_str(p, "\nmax_tick_ms,"); p = put_dec(p, D.max_tick_us / 1000u);
    p = put_str(p, ",at_ms,"); p = put_int(p, D.max_tick_at);
    p = put_str(p, "\ncard_writes,"); p = put_dec(p, D.writes);
    p = put_str(p, "\nmax_write_ms,"); p = put_dec(p, D.max_write_us / 1000u);
    p = put_str(p, ",at_ms,"); p = put_int(p, D.max_write_at);
    p = put_str(p, "\nstock_read_fail,"); p = put_dec(p, D.stock_fail);
    p = put_str(p, "\ncount_read_fail,"); p = put_dec(p, D.cntfail);
    p = put_str(p, "\ndata_read_fail,"); p = put_dec(p, D.datafail);
    p = put_str(p, "\nfifo_overflow,"); p = put_dec(p, D.overflow);
    p = put_str(p, "\nfifo_desync,"); p = put_dec(p, D.desync);
    p = put_str(p, "\ngyro_setup_changed,"); p = put_dec(p, D.reconf);
    p = put_str(p, "\ngyro_setup_write_fails,"); p = put_dec(p, G.setup_fails);
    p = put_str(p, "\ngaps,"); p = put_dec(p, D.gaps);
    p = put_str(p, ",total_ms,"); p = put_dec(p, D.gap_ms);
    p = put_str(p, "\nfirst_frame,seen,"); p = put_dec(p, L.ff_seen);
    p = put_str(p, ",copy_minus_first_us,"); p = put_int(p, L.ff_seen && L.frames_in ? us_diff(L.ff_ts, L.t_first) : 0);
    p = put_str(p, ",copy_minus_estimate_us,"); p = put_int(p, L.ff_seen ? us_diff(L.ff_ts, L.t0) : 0);
    p = put_str(p, "\ni2c_slow,"); p = put_dec(p, D.i2c_slow);
    p = put_str(p, ",max_ms,"); p = put_dec(p, D.max_i2c_us / 1000u);
    p = put_str(p, ",reg,"); p = put_hexn(p, D.max_i2c_reg, 2);
    p = put_str(p, ",len,"); p = put_dec(p, D.max_i2c_len);
    p = put_str(p, "\nstalls,"); p = put_dec(p, D.stalls);
    p = put_str(p, "\noverlaps,"); p = put_dec(p, D.clamps);
    p = put_str(p, "\naccel,"); p = put_dec(p, L.acc_on);
    p = put_str(p, ",accel_config0,"); p = put_hexn(p, L.acc_cfg & 0xFFu, 2);
    p = put_str(p, "\nevents,"); p = put_dec(p, D.n);
    p = put_str(p, "\nt_ms,event,name,value,...\n");
    for (uint32_t i = 0; D.ev && i < D.n && i < DIAG_EVENTS; i++) {
        const struct diag_ev *e = &D.ev[i];
        p = put_int(p, e->t_ms); *p++ = ',';
        p = put_str(p, diag_name(e->type, 0));
        for (int k = 0; k < 4; k++) {
            const char *nm = diag_name(e->type, k + 1);
            if (!nm) break;
            *p++ = ','; p = put_str(p, nm); *p++ = ',';
            if (e->type == DE_RECONF) p = put_hexn(p, (uint32_t)e->v[k], 8);
            else p = put_int(p, e->v[k]);
        }
        *p++ = '\n';
    }
    uint32_t n = (uint32_t)(p - (char *)L.buf);
    ZF_REMOVE(path);              /* a new entry: an overwritten one keeps its old date (camera) */
    int32_t fd = ZF_OPEN(path, ZO_CREATE, ATTR_ARCHIVE);
    if (fd < 0) return;
    f_write(fd, L.buf, n);
    ZF_CLOSE(fd);
}

static void log_close(uint64_t now)
{
    frames_take();
    if (L.cal) cal_window(1);
    if (L.fd >= 0) { log_flush(); ZF_CLOSE(L.fd); L.fd = -1; }
    /* this clip takes the older entry: if that one still waits, now or never */
    if (Ep[En ^ 1u].pending) { Ecur = &Ep[En ^ 1u]; embed_run(now, 1); }
    if (Ep[En].pending) Ep[En].deadline = now + EMBED_WAIT_US;   /* counts from the last stop */
    En ^= 1u; Ecur = &Ep[En];
    /* DSC_0001.~OV -> DSC_0001.MOV, the name the stock writer renames it to */
    str_cpy(E.mov, L.vpath, sizeof E.mov);
    {
        int mov = up(L.vpath[L.dot + 2]) == 'O';
        E.mov[L.dot + 1] = 'M'; E.mov[L.dot + 2] = mov ? 'O' : 'P'; E.mov[L.dot + 3] = mov ? 'V' : '4';
    }
    str_cpy(E.tmp, L.tpath, sizeof E.tmp);
    /* the clip's first frame: counted frame 1; a split's next part starts at its first
     * frame; a clip that started the module may have begun before its frames were seen:
     * the first-frame copy, else back from the first one seen at the period */
    E.disp_us = L.frames_in > 1u && L.n_last > L.n_first ?
                (double)(L.t_last - L.t_first) / (double)(L.n_last - L.n_first) : 0.0;
    E.n0 = L.n_first; E.n_last = L.n_last; E.t1 = L.t_first;
    E.t1_src = L.frames_in ? T1_FRAME : T1_NONE;
    if (L.frames_in && L.cont) E.t1_src = T1_SPLIT;
    else if (L.frames_in && L.n_first > 1u) {
        if (L.ff_seen && L.ff_ts < L.t_first) { E.t1 = L.ff_ts; E.t1_src = T1_COPY; E.n0 = 1u; }
        else if (E.disp_us > 0.0) {
            E.t1 = L.t_first - (uint64_t)(E.disp_us * (double)(L.n_first - 1u)); E.t1_src = T1_BACK; E.n0 = 1u;
        }
        /* neither (one counted frame seen, no first-frame copy): t1 stays that frame's
         * time and n0 its count */
    }
    {
        struct cfg *c = &E.c;
        uint8_t *d = (uint8_t *)c;
        for (uint32_t i = 0; i < sizeof *c; i++) d[i] = 0;
        c->width = 1920u; c->height = 1080u;                     /* the embed reads them from tkhd */
        c->readout_us = 9000u;
        c->imu_hz = G.odr_us ? 1000000u / G.odr_us : 200u;
        for (int i = 0; i < 3; i++) c->bias[i] = L.bias[i];
        uint32_t fs = L.acc_cfg >> 5;                            /* ACCEL_FS_SEL 0 +-16 g ... 3 +-2 g */
        c->ascale = L.acc_on ? 9.80665f / (float)(2048u << (fs > 3u ? 0u : fs)) : 0.0f;
    }
    E.raw_bytes = L.bytes; E.temp_fail = L.fails && !L.bytes; E.focal0 = L.focal_first; E.tv0 = L.tv_first;
    E.nf = E.vts = E.vdelta = E.trak = E.tries = E.ms = E.rows = E.cut = 0; E.mov_size = 0;
    E.result = EM_NONE; E.pending = 1; E.deadline = now + EMBED_WAIT_US;
    E.mfd = -1; E.phase = 0; E.suspends = 0; E.tag_focal = 0; E.focal_src = FS_NONE;
    E.tag_exp_us = 0; E.exp_src = FS_NONE; E.left_free = E.left_raw = 0; E.end = 0;
    L.open = 0; L.closed_at = now;
    D.report = D.on;
}

static void log_open(const char *vp, uint32_t dot, uint64_t t0)
{
    str_cpy(L.last, vp, sizeof L.last);
    if (D.report) diag_report();                   /* the last clip's, embed still pending */
    /* diagnostics are off unless the card has A:\WL-GLOG.ON when the clip opens */
    {
        int32_t mfd = ZF_OPEN("A:\\WL-GLOG.ON", ZO_READ, ATTR_ARCHIVE);
        D.on = mfd >= 0;
        if (mfd >= 0) ZF_CLOSE(mfd);
    }
    if (!L.buf) {
        uint32_t sz = LOG_BUF + 64u + RD_BYTES + DIAG_EVENTS * sizeof(struct diag_ev);
        uint8_t *b = POOL_ALLOC(sz, 0);
        if (!b) { L.fails++; return; }
        L.buf = (uint8_t *)(((uint32_t)b + 63u) & ~63u);
        L.rd = L.buf + LOG_BUF;                       /* 64-byte aligned, whole lines */
        D.ev = (struct diag_ev *)(L.rd + RD_BYTES);
    }
    /* DSC_0001.~OV -> DSC_0001.~GY, the temporary file of the samples */
    str_cpy(L.tpath, vp, sizeof L.tpath);
    L.tpath[dot + 1] = '~'; L.tpath[dot + 2] = 'G'; L.tpath[dot + 3] = 'Y';
    L.fd = ZF_OPEN(L.tpath, ZO_CREATE, ATTR_ARCHIVE);
    str_cpy(L.vpath, vp, sizeof L.vpath);
    L.dot = dot;
    L.cont = L.split_next; L.split_next = 0;
    {
        struct diag_ev *ev = D.ev;
        uint32_t on = D.on;
        uint8_t *d = (uint8_t *)&D;
        for (uint32_t i = 0; i < sizeof D; i++) d[i] = 0;
        D.ev = ev; D.on = on;
    }
    {
        /* accel while the stock set-up has the accelerometer on (PWR_MGMT0 ACCEL_MODE
         * LP / LN) and a known full scale (ACCEL_FS_SEL 0..3) */
        uint32_t pwr = imu_reg(R_PWR), acfg = imu_reg(R_ACCEL_CFG0);
        L.acc_on = pwr <= 0xFFu && (pwr & 3u) >= 2u && acfg <= 0xFFu && (acfg >> 5) <= 3u;
        L.acc_cfg = acfg <= 0xFFu ? acfg : 0;
        L.acc[0] = L.acc[1] = L.acc[2] = 0;
        acc_update();                   /* the stock read of this tick succeeded (log_poll) */
    }
    L.ff_before = L.cand_ff; L.ff_seen = 0;
    L.t0 = t0;
    L.used = 0; L.bytes = 0; L.writes = 0; L.fails = L.fd < 0 ? 1u : 0u; L.raw_drops = 0;
    L.frames_in = L.n_first = L.n_last = 0; L.focal_cur = 0xFFFFu;
    L.focal_min = L.focal_max = L.focal_changes = 0;
    L.tv_cur = 0xFFFFu; L.tv_first = L.tv_min = L.tv_max = L.tv_changes = 0;
    /* The ring holds the counted frames since the last clip closed: this one's first
     * frames, even when the IMU task noticed the clip late. */
    {
        uint32_t h = FR.head;
        if (h - FR.tail > FR_RING) FR.tail = h - FR_RING;
    }
    FR.drops = 0;
    L.open = 1;
    L.cal = 1; L.cal_n = 0; L.cal_wins = 0; L.cal_from = 0; L.have_best = 0;
    for (int i = 0; i < 3; i++) { L.cal_sum[i] = 0; L.cal_sq[i] = 0; }
    /* 200 Hz while recording */
    if (P.cfg == 0 && G.gcfg != GYRO_CFG_200) G.req_cfg = GYRO_CFG_200;
}

/* IMU task, every tick: follow the movie writer (see the top of this file), and
 * embed the clip that ended once the stock writer has renamed it. */
static void log_poll(uint64_t now)
{
    char cur[PATH_MAX_LEN];
    uint32_t s = *MOVFS_HOLDER, dot = 0;
    if (s >= 0xC0000000u && s < 0xD0000000u && !(s & 3u)) {
        uint32_t n = *(volatile uint32_t *)s, id = *(volatile uint32_t *)(s + 4u);
        if (n >= 1u && n <= MOVFS_IDS && id >= 1u && id <= MOVFS_IDS)
            dot = clip_path((const volatile char *)(MOVFS_CTX(s, id) + MOVFS_PATH), cur);
    }
    if (L.open && (!dot || !str_eq(cur, L.vpath))) {
        L.split_next = dot != 0;                             /* another file of the same recording */
        log_close(now);
    }
    /* embeds only while the camera records nothing (a stopped one goes on afterwards) */
    if (!L.open && embed_waiting() && !movfs_recording()) embed_run(now, 0);
    if (D.report && !L.open && !embed_waiting()) diag_report();
    if (!dot) { L.cand = 0; L.last[0] = 0; L.split_next = 0; return; }   /* no clip open */
    if (L.open || str_eq(cur, L.last)) return;              /* this file is (or was) logged */
    if (L.cand && str_eq(cur, L.cand_path)) { L.cand = 0; log_open(cur, dot, L.cand_t); return; }
    str_cpy(L.cand_path, cur, sizeof L.cand_path);
    /* the clip that started the module was noticed when it armed, one tick earlier */
    int first = now - G.t_armed < JUST_ARMED_US;
    L.cand_ff = rd64(FF_TS);                                 /* the previous clip's first frame */
    /* ... unless it is this clip's already: made after the last clip closed (this one was
     * noticed late, e.g. while the IMU task embedded the one before), or, for the clip
     * that started the module, made in the last 10 s (nothing was recorded with the
     * module off; the frames before it ran are put back) */
    if (L.cand_ff && ((L.closed_at && L.cand_ff > L.closed_at) || (first && now - L.cand_ff < 10000000u)))
        L.cand_ff = 0;
    L.cand = 1; L.cand_t = (first ? G.t_armed : now) + MOVIE_START_US;
}

/* Every sample of the clip goes to the buffer (raw, with the tick's accel); the first
 * seconds also choose the clip bias. */
static void log_sample(uint64_t t, const int16_t g[3])
{
    if (!L.open || !L.buf) return;
    int16_t v[6] = { g[0], g[1], g[2], L.acc[0], L.acc[1], L.acc[2] };
    raw_put((uint32_t)t, (uint32_t)(t >> 32) & ~RAW_LENS, v);
    if (!L.cal) return;
    if (!L.cal_from) L.cal_from = t + CAL_SKIP_US;            /* skip the start-up transient */
    if (t >= L.cal_from) {
        if (t >= L.cal_from + CAL_WIN_US) {
            L.cal_from += CAL_WIN_US;
            cal_window(0);
            if (!L.cal) return;
        }
        L.cal_n++;
        for (int i = 0; i < 3; i++) { L.cal_sum[i] += g[i]; L.cal_sq[i] += (int64_t)g[i] * g[i]; }
    }
}

/* The stock IMU task period (gyro_evr.c period_ctl) at 10 ms while logging */
static void log_period(void)
{
    period_ctl();
    if (G.per_cfg && G.per_orig >= 30u && G.per_orig <= 100u) {
        volatile uint32_t *per = (volatile uint32_t *)(G.per_cfg + 0x20u);
        if (*per != 10u) *per = 10u;
    }
}

/* Is the gyro still set up as we left it? Something else in the camera may write
 * the ICM-42605. Compared: gyro power bits, GYRO_CONFIG0, FIFO_CONFIG, FIFO_CONFIG1;
 * the accelerometer bits stay stock's. A change is logged and the set-up redone. */
static int setup_check(uint64_t now)
{
    uint32_t pwr = log_reg(R_PWR), gcfg = log_reg(R_GCFG), f = log_reg(R_FIFO_CFG), f1 = log_reg(R_FIFO_CFG1);
    if ((pwr | gcfg | f | f1) > 0xFFu) return 1;            /* a read failed: no verdict */
    if ((pwr & 0x0Cu) == 0x0Cu && gcfg == G.gcfg && f == 0x40u && f1 == 0x02u) return 1;
    D.reconf++;
    diag(DE_RECONF, now, (int32_t)(pwr << 24 | gcfg << 16 | f << 8 | f1),
         (int32_t)(0x0C000000u | G.gcfg << 16 | 0x4002u));
    uint32_t g = G.gcfg;
    imu_setup(0);
    if (g != G.gcfg) { imu_write(R_GCFG, (uint8_t)g); G.gcfg = g; G.odr_us = g == GYRO_CFG_200 ? 5000u : 10000u; }
    return 0;
}

/* gyro_evr.c imu_tick() (v52) while a clip is recording, minus product_tick();
 * every integrated sample also goes to the clip's ring, and the frames whose
 * interval it covers become track samples. */
static void log_tick(uint32_t stock_result, uint64_t now)
{
    G.busy_imu = 1; barrier();
    uint32_t nvalid = 0, partial = 0, fifo_bytes = 0;
    if (D.last_tick) {
        uint32_t gap = (uint32_t)(now - D.last_tick);
        if (gap > D.max_tick_us) { D.max_tick_us = gap; D.max_tick_at = diag_t(now); }
        if (gap > DIAG_STALL_US) {
            uint32_t outside = D.exit_us && now > D.exit_us ? (uint32_t)(now - D.exit_us) : 0;
            D.stalls++; D.after_stall = 1;
            diag(DE_STALL, now, (int32_t)(gap / 1000u), (int32_t)(outside / 1000u));
        }
    }
    D.last_tick = now; D.ticks++;
    first_frame_check(now);
    /* the frames since the last tick go to the temp file before this tick's samples:
     * after a stall, a lens change of the stall comes before the samples of its time */
    frames_take();
    if (stock_result != 1) {                     /* stock's own read failed: leave the bus alone */
        D.stock_fail++;
        if (!D.stock_run++) diag(DE_STOCK, now, 0, 0);
        goto out;
    }
    D.stock_run = 0;
    acc_update();
    if (G.paused || now < G.backoff_until) goto out;
    uint8_t *tmp = G.tmp;
    uint64_t tcount; uint32_t got = 0;
    G.ntrans = 0; G.io_us = 0;
    if (P.cfg != 0) {
        /* the gyro is in its stock set-up (between clips): start it at 200 Hz; a write
         * that failed: again on a later tick */
        if (now >= G.setup_at) {
            if (imu_setup(0)) {
                imu_write(R_GCFG, (uint8_t)GYRO_CFG_200); imu_write(R_SPR, 0x02);
                G.gcfg = GYRO_CFG_200; G.odr_us = 5000u;
            } else G.setup_at = now + SETUP_RETRY_US;
        }
        log_period();
        goto out;
    }
    uint32_t rq = G.req_cfg;
    if (rq) {
        imu_write(R_GCFG, (uint8_t)rq); imu_write(R_SPR, 0x02);
        G.gcfg = rq; G.odr_us = rq == GYRO_CFG_100 ? 10000u : rq == GYRO_CFG_200 ? 5000u : 2000u;
        G.t_last = 0; G.req_cfg = 0;
        goto out;
    }
    log_period();
    if (++D.check_tick >= CHECK_TICKS) { D.check_tick = 0; if (!setup_check(now)) goto out; }
    {
        uint8_t c[2] = { 0, 0 };
        if (!log_read(R_FIFO_COUNT, c, 2)) {
            D.cntfail++; diag(DE_CNTFAIL, now, 0, 0);
            G.backoff_until = now + LOG_RETRY_US; goto out;
        }
        tcount = time_us();
        uint32_t count = (G.intf0 & 0x20) ? ((uint32_t)c[0] << 8 | c[1]) : ((uint32_t)c[1] << 8 | c[0]);
        if (G.intf0 & 0x40) count *= 8;
        uint32_t want = count & ~7u;
        fifo_bytes = count;
        if (want >= 2000u || want > TMP_BYTES) {
            /* full: stream-to-FIFO keeps the newest 255 packets; read them all and date them
             * back from now (gyro_evr flushes here and loses the whole 1.275 s) */
            D.overflow++; diag(DE_OVERFLOW, now, (int32_t)want, 0);
            if (want > (TMP_BYTES & ~7u)) want = TMP_BYTES & ~7u;
            G.t_last = 0;
        }
        while (got < want) {
            uint32_t n = want - got > LOG_CHUNK ? LOG_CHUNK : want - got;
            if (!log_read(R_FIFO_DATA, tmp + got, n)) {
                /* keep what was read (the oldest packets); the rest waits in the FIFO */
                D.datafail++; diag(DE_DATAFAIL, now, (int32_t)got, (int32_t)want);
                G.backoff_until = time_us() + LOG_RETRY_US; partial = 1;
                break;
            }
            got += n;
        }
    }
    for (uint32_t i = 0; i + 8 <= got; i += 8) {
        if (tmp[i] & 0x80) continue;
        if ((tmp[i] & 0xFC) != 0x20) {
            D.desync++; diag(DE_DESYNC, now, (int32_t)i, tmp[i]);
            imu_write(R_SPR, 0x02); G.t_last = 0; nvalid = 0; goto out;
        }
        nvalid++;
    }
    if (!nvalid) {
        if (D.after_stall) { D.after_stall = 0; diag(DE_AFTER, now, (int32_t)fifo_bytes, 0); }
        if (D.last_sample && now - D.last_sample > EMPTY_CHECK_US && !D.empty_checked) {
            D.empty_checked = 1; setup_check(now);
        }
        goto out;
    }
    D.empty_checked = 0;
    G.empty_run = 0;
    uint64_t first = G.t_last + G.odr_us;
    uint64_t ideal_first = tcount - (uint64_t)(nvalid - 1) * G.odr_us;
    int64_t err = (int64_t)(ideal_first - first);
    if (D.after_stall) {
        /* the FIFO after a pause: bytes waiting, and how far "now - packets" is from the
         * running sample clock */
        int64_t e = G.t_last ? err : 0;
        if (e > 0x7FFFFFFF) e = 0x7FFFFFFF;
        if (e < -0x7FFFFFFF) e = -0x7FFFFFFF;
        diag4(DE_AFTER, now, (int32_t)fifo_bytes, (int32_t)nvalid, (int32_t)e, 0);
        D.after_stall = 0;
    }
    if (partial && G.t_last) {
        /* the oldest packets of the FIFO: they follow the previous ones, not "now" */
    } else if (G.t_last == 0 || err > 20000 || err < -20000) first = ideal_first;
    else first = (uint64_t)((int64_t)first + err / 16);
    if (first <= G.t_last) {
        /* more packets than time since the last one: dated just after it (camera:
         * after pauses, 1 us steps) */
        uint64_t ov = G.t_last + 1u - first;
        D.clamps++;
        diag4(DE_CLAMP, now, (int32_t)(ov > 0x7FFFFFFFu ? 0x7FFFFFFFu : ov), (int32_t)nvalid, (int32_t)fifo_bytes,
              (int32_t)D.stalls);
        first = G.t_last + 1;
    }
    if (D.last_sample && first > D.last_sample + G.odr_us + 20000u) {
        uint32_t gap = (uint32_t)(first - D.last_sample - G.odr_us);
        D.gaps++; D.gap_ms += gap / 1000u;
        diag(DE_GAP, first, (int32_t)(gap / 1000u), (int32_t)nvalid);
    }
    uint32_t idx = 0;
    for (uint32_t i = 0; i + 8 <= got; i += 8) {
        const uint8_t *p = tmp + i;
        if ((p[0] & 0x80) || !(p[0] & 0x20)) continue;
        int16_t g[3];
        for (int k = 0; k < 3; k++) {
            uint8_t a = p[1 + 2 * k], b = p[2 + 2 * k];
            g[k] = (int16_t)((G.intf0 & 0x10) ? (a << 8 | b) : (b << 8 | a));
        }
        integrate(g[0], g[1], g[2]);
        G.t_last = first + (uint64_t)idx * G.odr_us;
        log_sample(G.t_last, g);
        idx++;
    }
    D.last_sample = G.t_last;
    G.imu_t = tcount;
out:
    /* card writes between batches, once enough text waits */
    if (L.open) {
        frames_take();
        if (L.used >= LOG_FLUSH_AT) log_flush();
    }
    D.exit_us = time_us();
    barrier(); G.busy_imu = 0;
}

/* L and E, zeroed, once (IMU task); 0 while the pool has no room */
static int state_alloc(void)
{
    if (Lp) return 1;
    uint32_t n = (sizeof(struct lstate) + 2u * sizeof(struct estate) + 7u) & ~7u;
    uint8_t *b = POOL_ALLOC(n, 0);
    if (!b) return 0;
    for (uint32_t i = 0; i < n; i++) b[i] = 0;
    Ep = (struct estate *)(b + ((sizeof(struct lstate) + 7u) & ~7u));
    Ecur = Ep; En = 0;
    Lp = (struct lstate *)b;
    L.fd = -1;
    return 1;
}

/* The frame ring, once (the IMU task; the frame hook only writes once it is set) */
static void frames_ring(void)
{
    if (FR.ring) return;
    struct fr *r = POOL_ALLOC(FR_RING * sizeof(struct fr), 0);
    if (!r) return;
    for (uint32_t i = 0; i < FR_RING * sizeof(struct fr) / 4u; i++) ((volatile uint32_t *)r)[i] = 0;
    FR.head = FR.tail = 0;
    __asm__ volatile("dmb" ::: "memory");
    FR.ring = r;
}

/* IMU-task hook */
static void imu_tick(uint32_t stock_result)
{
    uint64_t now = time_us();
    if (!state_alloc()) return;
    frames_ring();
    if (stock_result != 1) {                       /* stock's own read failed: leave the bus alone */
        if (L.open) log_tick(stock_result, now);   /* (only counted for the diagnostics) */
        return;
    }
    log_poll(now);
    if (L.open) { log_tick(stock_result, now); return; }
    if (P.cfg != 2) {                              /* the clip ended: stock registers and period */
        G.busy_imu = 1; barrier();
        if (P.cfg == 0) { gz_keep(); P.cfg = 1; }  /* the bias once per clip */
        /* until every register is back (a transient I2C error: again a little later) */
        if (now >= G.setup_at && !imu_setup(2)) G.setup_at = now + SETUP_RETRY_US;
        period_ctl();
        barrier(); G.busy_imu = 0;
    }
}

/* First run (evr_builtin autostart, IMU task): find the IMU, note its stock
 * registers, load the saved bias, install the hook. The gyro stays in its stock
 * set-up until a clip opens. Any doubt: the hook is not installed. */
static uint32_t arm(struct context *c)
{
    if (*(volatile uint32_t *)0x1021C360u == 0xFC6AF7FFu) return 0;   /* IMU-task hook missing */
    if (!G.tmp) {
        uint8_t *p = POOL_ALLOC(TMP_BYTES, 0);
        if (!p) return 0;
        G.tmp = p;
    }
    if (!imu_ok()) return 0;
    G.whoami = imu_reg(R_WHOAMI);
    if (G.whoami != 0x42) return 0;
    G.intf0 = imu_reg(R_INTF0);
    P.pwr_stock = imu_reg(R_PWR); P.gcfg_stock = imu_reg(R_GCFG);
    P.fcfg_stock = imu_reg(R_FIFO_CFG); P.fcfg1_stock = imu_reg(R_FIFO_CFG1);
    if ((G.intf0 | P.pwr_stock | P.gcfg_stock | P.fcfg_stock | P.fcfg1_stock) > 0xFF) return 0;
    P.cfg = 2; G.odr_us = 5000u; G.gcfg = GYRO_CFG_200; G.t_armed = time_us();
    {
        int32_t b[3];
        if (gz_load(b)) {
            for (int i = 0; i < 3; i++) { G.bias[i] = b[i] / 1000.0; P.saved[i] = b[i]; }
            P.have_saved = 1; P.loaded = 1; G.biased = 1;
        }
    }
    barrier();
    *IMU_HOOK_CELL = (uint32_t)imu_tick;
    barrier();
    c->armed = 1;
    return 1;
}

static uint32_t module_run(const struct z30_module_api *api, void *vctx)
{
    (void)api;
    struct context *c = vctx;
    return c->armed ? 1 : arm(c);
}

__attribute__((section(".text.entry"), used))
uint32_t module_init(const struct z30_module_api *api, void *ctx)
{
    (void)ctx;
    if (api->version < 2 || api->size < 20) return 0;
    return api->set_run_handler(module_run);
}

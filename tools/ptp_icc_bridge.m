// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/*
 * macOS ImageCaptureCore USB PTP bridge for tools/ptp_icc.py.
 *
 * Binary protocol over stdin/stdout (little-endian). Diagnostics go to stderr.
 *
 * Startup handshake (stdout):
 *   u32 name_length
 *   u8[name_length]      UTF-8 camera display name
 *
 * Request (stdin, repeated until EOF or command_length == 0):
 *   u32 command_length   (0 requests clean shutdown)
 *   u32 output_length    (0 for no-data / device-to-host commands)
 *   u8[command_length]   raw PTP command container
 *   u8[output_length]    optional host-to-device payload
 *
 * Response (stdout, one per request):
 *   u16 ptp_response_code
 *   u16 error_flag       (0 = ok, 1 = transport/PTP error, 2 = command timeout)
 *   u32 input_length
 *   u8[input_length]     optional device-to-host payload
 */

#import <Foundation/Foundation.h>
#import <ImageCaptureCore/ImageCaptureCore.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int read_exact(void *buf, size_t n) {
    uint8_t *p = (uint8_t *)buf;
    while (n > 0) {
        size_t got = fread(p, 1, n, stdin);
        if (got == 0) return 0;
        p += got;
        n -= got;
    }
    return 1;
}

static int write_exact(const void *buf, size_t n) {
    const uint8_t *p = (const uint8_t *)buf;
    while (n > 0) {
        size_t put = fwrite(p, 1, n, stdout);
        if (put == 0) return 0;
        p += put;
        n -= put;
    }
    fflush(stdout);
    return 1;
}

@interface Z30Bridge : NSObject <ICDeviceBrowserDelegate, ICCameraDeviceDelegate>
@property (strong) ICCameraDevice *camera;
@property (copy) NSString *matchNorm;
@property (assign) double cmdTimeout;
@property (assign) BOOL opened;
@end

@implementation Z30Bridge
- (void)cameraDevice:(ICCameraDevice *)c didAddItems:(NSArray *)items {}
- (void)cameraDevice:(ICCameraDevice *)c didRemoveItems:(NSArray *)items {}
- (void)cameraDevice:(ICCameraDevice *)c didRenameItems:(NSArray *)items {}
- (void)cameraDeviceDidChangeCapability:(ICCameraDevice *)c {}
- (void)cameraDeviceDidRemoveAccessRestriction:(ICDevice *)d {}
- (void)cameraDeviceDidEnableAccessRestriction:(ICDevice *)d {}
- (BOOL)cameraDevice:(ICCameraDevice *)c shouldGetThumbnailOfItem:(ICCameraItem *)i { return NO; }
- (void)cameraDevice:(ICCameraDevice *)c didReceiveThumbnail:(CGImageRef)t forItem:(ICCameraItem *)i error:(NSError *)e {}
- (void)cameraDevice:(ICCameraDevice *)c didReceiveMetadata:(NSDictionary *)m forItem:(ICCameraItem *)i error:(NSError *)e {}
- (void)cameraDevice:(ICCameraDevice *)c didReceivePTPEvent:(NSData *)event {}
- (void)deviceDidBecomeReadyWithCompleteContentCatalog:(ICCameraDevice *)d {}
- (void)deviceBrowser:(ICDeviceBrowser *)b didRemoveDevice:(ICDevice *)d moreGoing:(BOOL)more {}
- (void)didRemoveDevice:(ICDevice *)d { exit(4); }
- (void)device:(ICDevice *)d didCloseSessionWithError:(NSError *)error { exit(0); }

- (void)deviceBrowser:(ICDeviceBrowser *)b didAddDevice:(ICDevice *)d moreComing:(BOOL)more {
    if (self.camera || d.usbVendorID != 0x04b0 || ![d isKindOfClass:ICCameraDevice.class]) return;
    NSString *norm = [[(d.name ?: @"") uppercaseString] stringByReplacingOccurrencesOfString:@" " withString:@""];
    if (self.matchNorm.length > 0 && ![norm containsString:self.matchNorm]) return;
    self.camera = (ICCameraDevice *)d;
    d.delegate = self;
    [d requestOpenSession];
}

- (void)device:(ICDevice *)d didOpenSessionWithError:(NSError *)error {
    if (error) {
        fprintf(stderr, "OpenSession error: %s\n", error.localizedDescription.UTF8String);
        exit(2);
    }
    self.opened = YES;
    NSData *nameData = [(d.name ?: @"Nikon Z 30") dataUsingEncoding:NSUTF8StringEncoding];
    uint32_t nlen = (uint32_t)nameData.length;
    if (!write_exact(&nlen, 4) || !write_exact(nameData.bytes, nlen)) exit(3);

    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        for (;;) {
            @autoreleasepool {
                uint32_t hdr[2];
                if (!read_exact(hdr, 8)) break;
                uint32_t cmdLen = hdr[0], outLen = hdr[1];
                if (cmdLen == 0) break;

                NSMutableData *cmd = [NSMutableData dataWithLength:cmdLen];
                if (!read_exact(cmd.mutableBytes, cmdLen)) break;

                NSData *outData = nil;
                if (outLen > 0) {
                    NSMutableData *ob = [NSMutableData dataWithLength:outLen];
                    if (!read_exact(ob.mutableBytes, outLen)) break;
                    outData = ob;
                }

                dispatch_semaphore_t sem = dispatch_semaphore_create(0);
                __block uint16_t cbStatus = 0;
                __block uint16_t cbErrFlag = 0;
                __block NSData *cbInData = nil;
                dispatch_async(dispatch_get_main_queue(), ^{
                    [self.camera requestSendPTPCommand:cmd
                                               outData:outData
                                            completion:^(NSData *data, NSData *resp, NSError *err) {
                        if (err || resp.length < 12) {
                            cbErrFlag = 1;
                            if (err) fprintf(stderr, "PTP error: %s\n", err.localizedDescription.UTF8String);
                        } else {
                            [resp getBytes:&cbStatus range:NSMakeRange(6, 2)];
                            cbInData = data;
                        }
                        dispatch_semaphore_signal(sem);
                    }];
                });

                dispatch_time_t deadline = dispatch_time(
                    DISPATCH_TIME_NOW, (int64_t)(self.cmdTimeout * (double)NSEC_PER_SEC));
                long timedOut = dispatch_semaphore_wait(sem, deadline);

                uint16_t status = 0;
                uint16_t errFlag = 0;
                uint32_t inLen = 0;
                NSData *inData = nil;
                if (timedOut != 0) {
                    errFlag = 2;
                    fprintf(stderr, "PTP command timed out after %.1fs\n", self.cmdTimeout);
                } else {
                    status = cbStatus;
                    errFlag = cbErrFlag;
                    inData = cbInData;
                    inLen = (uint32_t)inData.length;
                }

                uint8_t rhdr[8];
                memcpy(rhdr, &status, 2);
                memcpy(rhdr + 2, &errFlag, 2);
                memcpy(rhdr + 4, &inLen, 4);
                if (!write_exact(rhdr, 8)) break;
                if (inLen > 0 && !write_exact(inData.bytes, inLen)) break;
                if (timedOut != 0) break;
            }
        }
        dispatch_async(dispatch_get_main_queue(), ^{
            [self.camera requestCloseSession];
            dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)(0.5 * NSEC_PER_SEC)),
                           dispatch_get_main_queue(), ^{
                exit(0);
            });
        });
    });
}
@end

int main(int argc, char **argv) {
    @autoreleasepool {
        Z30Bridge *bridge = [Z30Bridge new];
        NSString *m = argc > 1 ? [NSString stringWithUTF8String:argv[1]] : @"Z 30";
        double timeout = 30.0;
        if (argc > 2) {
            double parsed = strtod(argv[2], NULL);
            if (parsed > 0.0) timeout = parsed;
        }
        bridge.matchNorm = [[m uppercaseString] stringByReplacingOccurrencesOfString:@" " withString:@""];
        bridge.cmdTimeout = timeout;

        ICDeviceBrowser *browser = [ICDeviceBrowser new];
        browser.delegate = bridge;
        [browser start];
        NSDate *deadline = [NSDate dateWithTimeIntervalSinceNow:12.0];
        while (!bridge.opened && [deadline timeIntervalSinceNow] > 0) {
            [[NSRunLoop currentRunLoop] runMode:NSDefaultRunLoopMode
                                     beforeDate:[NSDate dateWithTimeIntervalSinceNow:0.05]];
        }
        if (!bridge.opened) {
            fprintf(stderr, "No Nikon USB camera matching '%s' found (timed out)\n", m.UTF8String);
            [browser stop];
            return 1;
        }
        [[NSRunLoop currentRunLoop] run];
    }
    return 0;
}

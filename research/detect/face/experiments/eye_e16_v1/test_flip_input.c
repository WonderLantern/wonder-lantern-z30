#include <stdint.h>
#include <stdio.h>
#include <string.h>

#define SIDE 48u

static void pack_crop(const uint8_t *image, uint8_t *out, int flip_x)
{
    for (uint32_t y = 0; y < SIDE; y++) {
        uint8_t *row = out + (y / 2u) * SIDE * 2u + (y & 1u) * 2u;
        for (uint32_t x = 0; x < SIDE; x++) {
            uint32_t dest = flip_x ? SIDE - 1u - x : x;
            row[(dest / 2u) * 4u + (dest & 1u)] = image[y * SIDE + x];
        }
    }
}

static void unpack_crop(const uint8_t *packed, uint8_t *image)
{
    for (uint32_t y = 0; y < SIDE; y++) {
        for (uint32_t x = 0; x < SIDE; x++) {
            image[y * SIDE + x] = packed[(y / 2u) * SIDE * 2u + (y & 1u) * 2u
                                         + (x / 2u) * 4u + (x & 1u)];
        }
    }
}

int main(void)
{
    uint8_t image[SIDE * SIDE], mirrored[SIDE * SIDE];
    uint8_t packed[SIDE * SIDE], expected[SIDE * SIDE], restored[SIDE * SIDE];
    uint32_t seed = 0x10293847u;

    for (uint32_t sample = 0; sample < 1000; sample++) {
        for (uint32_t i = 0; i < SIDE * SIDE; i++) {
            seed = seed * 1664525u + 1013904223u;
            image[i] = (uint8_t)(seed >> 24);
        }
        for (uint32_t y = 0; y < SIDE; y++) {
            for (uint32_t x = 0; x < SIDE; x++) {
                mirrored[y * SIDE + x] = image[y * SIDE + SIDE - 1u - x];
            }
        }
        pack_crop(image, packed, 1);
        pack_crop(mirrored, expected, 0);
        if (memcmp(packed, expected, sizeof(packed)) != 0) {
            printf("mirrored crop mismatch at sample %u\n", sample);
            return 1;
        }
        unpack_crop(packed, restored);
        if (memcmp(restored, mirrored, sizeof(restored)) != 0) {
            printf("unpacked crop mismatch at sample %u\n", sample);
            return 1;
        }
    }
    puts("1000 packed mirrored-crop checks passed");
    return 0;
}

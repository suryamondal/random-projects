/* Renders the OLED screens with the firmware's own drawing code (screen.h)
 * and writes each as a magnified PPM image that looks like the blue OLED. */
#include <stdio.h>
#include <string.h>
#include "screen.h"

#define W 128
#define H 32
#define SCALE 8   /* pixel size in the output image */
#define GAP 1     /* dark gap between pixels */
#define BORDER 3  /* unlit border, in OLED pixels */

static const unsigned char ON[3]  = {120, 200, 255};
static const unsigned char OFF[3] = {12, 14, 24};

/* SSD1306 frame buffer: 8 vertical pixels per byte, one row of bytes per 8 lines */
static int pixel(u8g2_t *u, int x, int y) {
  return (u8g2_GetBufferPtr(u)[(y / 8) * W + x] >> (y % 8)) & 1;
}

static void dump(u8g2_t *u, const char *name, int inv) {
  char path[256];
  snprintf(path, sizeof path, "%s.ppm", name);
  FILE *f = fopen(path, "wb");
  if (!f) { perror(path); return; }
  int iw = (W + 2 * BORDER) * SCALE, ih = (H + 2 * BORDER) * SCALE;
  fprintf(f, "P6 %d %d 255\n", iw, ih);
  for (int py = 0; py < ih; py++) {
    for (int px = 0; px < iw; px++) {
      int x = px / SCALE - BORDER, y = py / SCALE - BORDER;
      int lit = x >= 0 && x < W && y >= 0 && y < H &&
                (px % SCALE) >= GAP && (py % SCALE) >= GAP &&
                (pixel(u, x, y) ^ inv);
      fwrite(lit ? ON : OFF, 1, 3, f);
    }
  }
  fclose(f);
}

int main(void) {
  u8g2_t u;
  /* same driver as the firmware, with a dummy bus: we only use its buffer */
  u8g2_Setup_ssd1306_128x32_univision_f(&u, U8G2_R0, u8x8_byte_empty, u8x8_dummy_cb);
  const uint32_t L = 3UL * 3600UL;

  struct { const char *name; uint32_t elapsed; int hold; uint16_t holdMs; } s[] = {
    {"normal",       2 * 3600 + 15 * 60 + 7,  0, 0},  /* 0:44:53 left      */
    {"flash-on",     L + 5,                   0, 0},  /* just rolled over  */
    {"flash-off",    L + 6,                   0, 0},
    {"count-a",      L + 3600 + 1,            0, 0},  /* badge filled      */
    {"count-b",      L + 3600 + 2,            0, 0},  /* badge outline     */
    {"count-12",     12 * L + 600,            0, 0},
    {"hold",         5000,                    1, 1800},
  };
  for (unsigned i = 0; i < sizeof s / sizeof s[0]; i++) {
    int inv = scr_draw(&u, s[i].elapsed, L, s[i].hold, s[i].holdMs, 3000);
    dump(&u, s[i].name, inv);
  }
  return 0;
}

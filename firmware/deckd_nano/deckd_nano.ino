// DeckD firmware for the Arduino Nano (ATmega328P, 16 MHz). Protocol v4.
//
// The PC renders (icons, text, OLED pages); the Nano composites them, owns the
// tile, pills, dots and motion, and stays responsive while doing it:
//   - own UART interrupt with a 256 byte ring, and credit flow control
//   - SPI written with fixed cycle timing, one address window per element
//   - OLED pages sent by the TWI interrupt
// No libraries. The sketch must not use the Arduino serial object: its own
// receive interrupt would clash with ours.
//
// Also understands the v3 line protocol (PAGE: TFT: OBS: IMG:), so an older
// daemon keeps working. 250000 baud, matching "baud:" in config.yaml.

#include <Arduino.h>
#include <avr/interrupt.h>
#include <avr/pgmspace.h>
#include <string.h>
#include <util/crc16.h>

#include "assets.h"

#define KICK 1  // 6 px whole-screen nudge on navigation; 0 turns it off
#define MARK(n) (GPIOR0 = (n))  // timing marks read by tools/nanosim

#define PIN_RST _BV(PB0)  // D8
#define PIN_DC _BV(PB1)   // D9
#define PIN_CS _BV(PB2)   // D10
#define BTN_MASK 0x1C     // D2 left, D3 middle, D4 right

#define ICON_REST ICON_X
#define INNER_L (TILE_X + 2)  // repaint limits inside the rounded tile
#define INNER_R (TILE_X + TILE - 2)
#define LINE_Y (TILE_Y + TILE + 3)  // launch progress line
#define DOT_SIZE 6

enum { F_PAGE = 2, F_ICON_BEGIN, F_ICON_DATA, F_FILL, F_STRIP, F_OLED, F_STATUS, F_PING = 11 };
enum { T_LEFT = 1, T_RIGHT = 2, T_PILL_E = 4, T_LAUNCH = 8, T_IDLE_E = 16 };
enum { LINE_OFF, LINE_RUNNING, LINE_DONE, LINE_ERROR };

// ------------------------------------------------------------------- UART ----
static volatile uint8_t rxHead;
static uint8_t rxTail;
static uint8_t rxBuf[256];  // indexes are uint8_t, so wrapping is free
static uint8_t credit;      // consumed bytes not yet reported to the PC
static bool linked;         // a v4 daemon said HELLO
static bool resync;         // a NAK is out; wait for a good frame

ISR(USART_RX_vect) {
  uint8_t data = UDR0;
  uint8_t head = rxHead;
  rxBuf[head] = data;
  rxHead = head + 1;
}

static void tx(uint8_t c) {
  while (!(UCSR0A & _BV(UDRE0))) {
  }
  UDR0 = c;
}

static void txs(const char *p) {
  char c;
  while ((c = pgm_read_byte(p++))) tx(c);
}

static uint8_t avail() { return rxHead - rxTail; }

// One byte 0x80|n acknowledges n*16 bytes, so drawing can never lose data.
static void consume(uint8_t n) {
  rxTail += n;
  if (!linked) return;
  uint16_t total = credit + n;
  if (total >= 32) {
    tx(0x80 | (total >> 4));
    total &= 15;
  }
  credit = total;
}

static void sendCap(char state) {
  txs(PSTR("CAP:4|1152|192|"));
  tx(state);
  tx('\n');
}

// ---------------------------------------------------------------- buttons ----
static volatile uint8_t edge;
static uint8_t held;  // debounced state, as PIND bits
static uint16_t changedAt[3];
static bool longSent;
static uint8_t todo;  // drawing the loop still owes the buttons

ISR(PCINT2_vect) { edge = 1; }

static void sendButton(char c) {
  txs(PSTR("BTN:"));
  tx(c);
  tx('\n');
}

// Called from the loop and between rows of long draws: the report to the PC
// leaves at once, the drawing follows.
static void keys() {
  edge = 0;
  uint16_t now = millis();
  uint8_t in = ~PIND & BTN_MASK;
  for (uint8_t i = 0; i < 3; i++) {
    uint8_t bit = 4 << i;
    if (!((in ^ held) & bit) || (uint16_t)(now - changedAt[i]) < 25) continue;
    held ^= bit;
    changedAt[i] = now;
    if (i == 1) {
      if (held & bit) {  // the middle button reports on release
        longSent = false;
        todo |= T_PILL_E;
      } else if (!longSent) {
        sendButton('E');
        todo |= T_LAUNCH;
      }
    } else if (held & bit) {
      sendButton(i ? 'R' : 'L');
      todo = (todo & ~(T_LEFT | T_RIGHT)) | (i ? T_RIGHT : T_LEFT);
    }
  }
  if ((held & 8) && !longSent && (uint16_t)(now - changedAt[1]) >= 600) {
    longSent = true;
    sendButton('H');
    todo |= T_IDLE_E;
  }
}

#define CHECK() \
  do {          \
    if (edge) keys(); \
  } while (0)

// ------------------------------------------------------------ SPI / ST7789 ---
// Two SPDR writes must be 17+ cycles apart at F_CPU/2. Timing it blind is
// faster than polling SPIF, and an interrupt can only lengthen the gap.
static inline __attribute__((always_inline)) void spiw(uint8_t b) {
  SPDR = b;
  __builtin_avr_delay_cycles(17);
}

static void cmd(uint8_t c) {
  PORTB &= ~PIN_DC;
  SPDR = c;
  __builtin_avr_delay_cycles(18);
  PORTB |= PIN_DC;
}

static void w16(uint16_t v) {
  spiw(v >> 8);
  spiw(v);
}

static void win(uint16_t x, uint8_t y, uint16_t w, uint8_t h) {
  cmd(0x2A);
  w16(x);
  w16(x + w - 1);
  cmd(0x2B);
  w16(y);
  w16(y + h - 1);
  cmd(0x2C);
}

// n pixels of one colour, 36 cycles each.
static void run(uint16_t n, uint16_t color) {
  uint8_t hi = color >> 8, lo = color;
  if (!n) return;
  asm volatile(
      "1: out %[d],%[h]\n"
      " rjmp .+0\n rjmp .+0\n rjmp .+0\n rjmp .+0\n"
      " rjmp .+0\n rjmp .+0\n rjmp .+0\n rjmp .+0\n nop\n"
      " out %[d],%[l]\n"
      " rjmp .+0\n rjmp .+0\n rjmp .+0\n rjmp .+0\n rjmp .+0\n rjmp .+0\n nop\n"
      " sbiw %[n],1\n brne 1b\n"
      : [n] "+w"(n)
      : [d] "I"(_SFR_IO_ADDR(SPDR)), [h] "r"(hi), [l] "r"(lo));
}

static void fill(uint16_t x, uint8_t y, uint16_t w, uint8_t h, uint16_t color) {
  if (!w || !h) return;
  win(x, y, w, h);
  while (h--) {
    run(w, color);
    CHECK();
  }
}

static void hscroll(int8_t offset) {
  cmd(0x37);
  w16(offset < 0 ? 320 + offset : offset);
}

// Blend k/3 of the way from a to b (for antialiased edges).
static uint16_t mix(uint16_t a, uint16_t b, uint8_t k) {
  uint8_t j = 3 - k;
  uint8_t r = ((uint8_t)(a >> 11) * j + (uint8_t)(b >> 11) * k + 1) / 3;
  uint8_t g = ((uint8_t)((a >> 5) & 63) * j + (uint8_t)((b >> 5) & 63) * k + 1) / 3;
  uint8_t bl = ((uint8_t)(a & 31) * j + (uint8_t)(b & 31) * k + 1) / 3;
  return (uint16_t)r << 11 | (uint16_t)g << 5 | bl;
}

static uint8_t level2(const uint8_t *packed, uint8_t x) {
  return (pgm_read_byte(packed + (x >> 2)) >> (6 - 2 * (x & 3))) & 3;
}

// One side of a rounded row: nothing, a few blended pixels, then solid. `span`
// holds where those start, so only the edge pixels cost a table lookup.
static uint8_t cornerOpen(const uint8_t *corner, const uint8_t *span, const uint16_t *shade) {
  uint8_t x = pgm_read_byte(span), solid = pgm_read_byte(span + 1);
  run(x, shade[0]);
  for (; x < solid; x++) w16(shade[level2(corner, x)]);
  return solid;
}

static void cornerClose(const uint8_t *corner, const uint8_t *span, const uint16_t *shade) {
  uint8_t start = pgm_read_byte(span), x = pgm_read_byte(span + 1);
  while (x > start) w16(shade[level2(corner, --x)]);
  run(start, shade[0]);
}

static uint16_t tileRow(uint8_t y) { return pgm_read_word(&TILE_ROWS[y]); }

static void drawTile() {
  win(TILE_X, TILE_Y, TILE, TILE);
  for (uint8_t y = 0; y < TILE; y++) {
    uint16_t color = tileRow(y);
    uint8_t k = y < TILE_RADIUS ? y : (y >= TILE - TILE_RADIUS ? TILE - 1 - y : 255);
    if (k == 255) {
      run(TILE, color);
    } else {
      uint16_t shade[4] = {C_BG, mix(C_BG, color, 1), mix(C_BG, color, 2), color};
      const uint8_t *row = TILE_CORNER + k * TILE_CORNER_STRIDE;
      uint8_t inset = cornerOpen(row, TILE_SPAN + 2 * k, shade);
      run(TILE - 2 * inset, color);
      cornerClose(row, TILE_SPAN + 2 * k, shade);
    }
    CHECK();
  }
}

// ----------------------------------------------------------------- pills -----
static uint16_t accent = C_ACCENT;

// Fill, rounded ends and label in a single pass over one window. Going back to
// idle can wait, so a new press cuts it short (returns false, redrawn later).
static bool drawPill(uint8_t index, bool pressed) {
  uint16_t body = pressed ? accent : C_PILL;
  uint16_t ink = pressed ? C_BG : C_INK;
  uint16_t shade[4] = {C_BG, mix(C_BG, body, 1), mix(C_BG, body, 2), body};
  uint16_t text[4] = {body, mix(body, ink, 1), mix(body, ink, 2), ink};
  const uint8_t *label = index == 0 ? LABEL_LEFT : (index == 1 ? LABEL_RIGHT : LABEL_OPEN);
  uint8_t w = index == 0 ? LABEL_LEFT_W : (index == 1 ? LABEL_RIGHT_W : LABEL_OPEN_W);
  uint8_t h = index == 0 ? LABEL_LEFT_H : (index == 1 ? LABEL_RIGHT_H : LABEL_OPEN_H);
  uint8_t left = (PILL_W - w) / 2, top = (PILL_H - h) / 2;
  win(index == 0 ? PILL_X0 : (index == 1 ? PILL_X1 : PILL_X2), PILL_Y, PILL_W, PILL_H);
  for (uint8_t y = 0; y < PILL_H; y++) {
    uint8_t k = y < PILL_RADIUS ? y : PILL_H - 1 - y;
    const uint8_t *row = PILL_CORNER + k * PILL_CORNER_STRIDE;
    uint8_t inset = cornerOpen(row, PILL_SPAN + 2 * k, shade);
    uint8_t line = y - top;
    if (line < h) {
      run(left - inset, body);
      const uint8_t *bits = label + line * (w / 4);
      for (uint8_t x = 0; x < w / 4; x++) {
        uint8_t four = pgm_read_byte(bits + x);
        if (!four) {  // most of a label is background: the fast loop for it
          run(4, body);
          continue;
        }
        for (uint8_t i = 0; i < 4; i++, four <<= 2) w16(text[four >> 6]);
      }
      run(PILL_W - left - w - inset, body);
    } else {
      run(PILL_W - 2 * inset, body);
    }
    cornerClose(row, PILL_SPAN + 2 * k, shade);
    CHECK();
    if (!pressed && (todo & (T_LEFT | T_RIGHT | T_PILL_E))) return false;
  }
  return true;
}

// --------------------------------------------------------------- page dots ---
static uint8_t page, total;
static uint8_t dotFrom, dotTo;  // left edges, from the first dot
static uint16_t dotAt, dotL, dotR;
static bool dotMoving;

static uint8_t dotSpacing() { return total > 10 ? 10 : 14; }
static bool dotsShown() { return total > 1 && total <= 16; }
static uint16_t dotFirst() { return (320 - (dotSpacing() * (total - 1) + DOT_SIZE)) / 2; }
static uint16_t dotX(uint8_t p) { return dotFirst() + (uint16_t)(p - 1) * dotSpacing(); }

// Paint [from, to) of the dot row; the active capsule covers [a, b + DOT_SIZE).
static void dots(uint16_t from, uint16_t to, uint16_t a, uint16_t b) {
  uint8_t spacing = dotSpacing();
  uint16_t first = dotFirst(), last = dotX(total) + DOT_SIZE;
  win(from, DOT_Y, to - from, DOT_SIZE);
  for (uint8_t y = 0; y < DOT_SIZE; y++) {
    uint8_t in = (y == 0 || y == DOT_SIZE - 1) ? 1 : 0;
    uint8_t phase = (from - first) % spacing;
    for (uint16_t x = from; x < to; x++) {
      uint16_t color = C_BG;
      if (x >= a + in && x < b + DOT_SIZE - in)
        color = accent;
      else if (x < last && phase >= in && phase < DOT_SIZE - in)
        color = C_DOT;
      run(1, color);
      if (++phase == spacing) phase = 0;
    }
  }
}

static void dotsReset() {
  dotMoving = false;
  fill(16, DOT_Y, 288, DOT_SIZE, C_BG);
  if (!dotsShown() || !page || page > total) return;
  uint16_t at = dotX(page);
  dots(dotFirst(), dotX(total) + DOT_SIZE, at, at);
  dotL = at;
  dotR = at + DOT_SIZE;
}

// The active dot stretches towards the new page, then its tail catches up.
static void dotsMove() {
  if (!dotsShown() || !page) return;
  dotFrom = dotL - dotFirst();
  dotTo = dotX(page) - dotFirst();
  dotAt = millis();
  dotMoving = true;
}

static uint16_t easeOut(uint16_t t, uint16_t duration) {  // 0..256
  if (t >= duration) return 256;
  uint16_t inv = 256 - (uint16_t)((uint32_t)t * 256 / duration);
  return 256 - (uint16_t)(((uint32_t)inv * inv * inv) >> 16);
}

static void dotsStep(uint16_t now) {
  uint16_t t = now - dotAt;
  int16_t from = dotFirst() + dotFrom, delta = (int16_t)dotTo - dotFrom;
  uint16_t head = from + (int16_t)(((int32_t)delta * easeOut(t, 110)) >> 8);
  uint16_t tail = from + (int16_t)(((int32_t)delta * easeOut(t, 180)) >> 8);
  uint16_t a = min(head, tail), b = max(head, tail);
  dots(min(a, dotL), max((uint16_t)(b + DOT_SIZE), dotR), a, b);
  dotL = a;
  dotR = b + DOT_SIZE;
  if (t >= 180) dotMoving = false;
}

// ------------------------------------------------------------------- icon ----
static uint8_t slot[SLOT];  // one RLE4 icon, so it can be redrawn at any x
static uint16_t palette[15];
static uint16_t iconLen, iconGot;  // iconLen 0: not receiving

static bool sliding;  // the icon is on its way in

// Rows of the icon with its left edge at x, painting the window [from, to).
// Returns false when a press cut it short.

static bool drawIcon(int16_t x, int16_t from, int16_t to) {
  const uint8_t *p = slot, *row = slot;
  // Everything per run is 8 bit, in icon columns: it is the hot loop.
  uint8_t before = x > from ? min(x, to) - from : 0;
  uint8_t first = from > x ? from - x : 0;
  uint8_t end = to > x + ICON ? ICON : (to > x ? to - x : 0);
  uint8_t after = to - from - before - (end > first ? end - first : 0);
  win(from, ICON_Y, to - from, ICON);
  for (uint8_t y = 0; y < ICON; y++) {
    uint16_t bg = tileRow(y + ICON_Y - TILE_Y);
    palette[0] = bg;
    run(before, bg);
    const uint8_t *resume = 0;
    if (*p == 0x0F) {  // same as the previous row
      resume = p + 1;
      p = row;
    } else {
      row = p;
    }
    uint8_t at = 0;
    while (at < ICON && p < slot + SLOT) {
      uint8_t b = *p++, n = b >> 4;
      if (!n) n = *p++;
      if (n > ICON - at) n = ICON - at;
      uint8_t left = at, right = at += n;
      if (left < first) left = first;
      if (right > end) right = end;
      if (right > left) {
        uint8_t length = right - left;
        if (length == 1)
          w16(palette[b & 15]);  // cheaper than setting up the loop
        else
          run(length, palette[b & 15]);
      }
    }
    run(after, bg);
    if (resume) p = resume;
    CHECK();
    // A new page drops the frame. So does the middle pill, which must not wait
    // for it: the slide draws it again on its next step.
    if (todo & (T_LEFT | T_RIGHT | (sliding ? T_PILL_E : 0))) return false;
  }
  return true;
}

static void clearColumns(int16_t x, uint8_t width) {
  win(x, ICON_Y, width, ICON);
  for (uint8_t y = 0; y < ICON; y++) {
    run(width, tileRow(y + ICON_Y - TILE_Y));
    CHECK();
  }
}

// ----------------------------------------------------------------- motion ----
// Remaining offset of an underdamped spring, *127, one entry per step.
static const int8_t SPRING[32] PROGMEM = {127, 119, 102, 81, 60, 40, 23, 9,
                                          -1,  -8,  -12, -14, -14, -13, -11, -9,
                                          -7,  -5,  -3,  -2,  -1,  0,   1,   1,
                                          1,   1,   1,   1,   0,   0,   0,   0};

static int8_t spring(uint16_t t, uint8_t stepMs, int8_t amplitude) {
  uint16_t i = t / stepMs;
  if (i > 31) i = 31;
  return ((int16_t)(int8_t)pgm_read_byte(&SPRING[i]) * amplitude) / 127;
}

static bool chrome;  // the page UI is up, not the waiting screen
static bool slideFull, fresh, kicking;  // fresh: icon not drawn yet
static int8_t slideDir, kickDir;
static uint16_t slideAt, kickAt, stepAt;
static int16_t iconX;
static int8_t cutX;  // where an abandoned frame was headed, from ICON_REST
static uint8_t wipeStep;
static int8_t wipeDir;
static bool tileClear;  // the icon area is bare tile
static uint8_t litPill = 255;  // left or right pill waiting to go idle
static uint8_t oldPill = 255;  // the other one, still to be redrawn idle
static uint16_t litAt;
static bool openLit;
static uint16_t openAt;
static uint8_t lineState, lineShown;
static uint16_t lineAt;

static void slideStep(uint16_t now) {
  uint16_t t = now - slideAt;
  bool last = t >= 31 * 9;
  int16_t x = ICON_REST + (last ? 0 : spring(t, 9, 22 * slideDir));
  if (slideFull) {  // a cut short icon is left over: clear beside the new one first
    if (x > INNER_L) clearColumns(INNER_L, x - INNER_L);
    if (x + ICON < INNER_R) clearColumns(x + ICON, INNER_R - x - ICON);
    iconX = x;
    slideFull = false;
    fresh = true;
    return;
  }
  if (x != iconX || fresh || cutX) {
    // Also cover what an abandoned frame left in its top rows.
    int16_t cut = cutX ? ICON_REST + cutX : iconX;
    int16_t from = max((int16_t)INNER_L, min(x, min(iconX, cut)));
    int16_t to = min((int16_t)INNER_R, (int16_t)(max(x, max(iconX, cut)) + ICON));
    MARK(7);
    bool whole = drawIcon(x, from, to);
    MARK(8);
    if (!whole) {
      cutX = x - ICON_REST;
      return;
    }
    cutX = 0;
    iconX = x;
    fresh = false;
  }
  if (last) {
    sliding = false;
    slideDir = 0;
    MARK(12);
  }
}

static void startSlide() {
  slideAt = millis();
  stepAt = slideAt - 16;  // first frame now
  slideFull = !tileClear;
  iconX = ICON_REST + 22 * slideDir;
  cutX = 0;
  fresh = true;
  tileClear = false;
}

static void iconReady() {
  MARK(3);
  if (slideDir) {
    sliding = true;
    if (!wipeStep) startSlide();  // else the wipe finishes first
  } else {
    wipeStep = 0;
    tileClear = false;
    drawIcon(ICON_REST, INNER_L, INNER_R);
  }
}

static void lineStop() {
  if (lineState != LINE_OFF) fill(ICON_X, LINE_Y, ICON, 2, C_BG);
  lineState = LINE_OFF;
  lineShown = 0;
}

static void openIdle() {
  if (openLit && drawPill(2, false)) openLit = false;
}

// Only the new columns are painted, so the line costs next to nothing.
static void lineStep(uint16_t now) {
  uint16_t t = now - lineAt;
  uint8_t width = lineShown;
  if (lineState == LINE_RUNNING) {
    width = (uint8_t)((56 * easeOut(t, 1200)) >> 8);
    if (t > 3000) {  // nobody answered
      lineStop();
      openIdle();
      return;
    }
  } else if (lineState == LINE_DONE) {
    width = min(ICON, lineShown + 8);
    if (t > 300) {
      lineStop();
      return;
    }
  } else if (t > 600) {
    lineStop();
    return;
  }
  if (width > lineShown) {
    fill(ICON_X + lineShown, LINE_Y, width - lineShown, 2, accent);
    lineShown = width;
  }
}

static void setStatus(uint8_t status) {
  if (!chrome) return;
  if (status == 1) {
    if (lineState != LINE_RUNNING) {
      lineStop();
      lineState = LINE_RUNNING;
      lineAt = millis();
    }
    return;
  }
  openIdle();
  if (status == 2 && lineState == LINE_RUNNING) {
    lineState = LINE_DONE;
    lineAt = millis();
  } else if (status == 3) {
    fill(ICON_X, LINE_Y, ICON, 2, 0xFACB);  // TEXT_COLORS "live" red
    lineState = LINE_ERROR;
    lineShown = ICON;
    lineAt = millis();
  } else {
    lineStop();
  }
}

static void animate(uint16_t now) {
  if (kicking) {
    uint16_t t = now - kickAt;
    kicking = t < 31 * 8;
    hscroll(kicking ? spring(t, 8, 6 * kickDir) : 0);
  }
  if (dotMoving) dotsStep(now);
  if (wipeStep) {  // the old icon leaves in the direction of travel
    uint8_t k = wipeStep++;
    clearColumns(wipeDir > 0 ? INNER_R - 21 * k : INNER_L + 21 * (k - 1), 21);
    if (wipeStep > 4) {
      wipeStep = 0;
      tileClear = true;
      MARK(6);
      if (sliding) startSlide();
    }
  } else if (sliding) {
    slideStep(now);
  }
  if (lineState != LINE_OFF) lineStep(now);
}

// What the presses look like. Runs right after the report went out.
static void buttons() {
  uint8_t t = todo;
  todo = 0;
  if (!chrome) return;
  uint16_t now = millis();
  if (t & (T_LEFT | T_RIGHT)) {
    int8_t dir = (t & T_RIGHT) ? 1 : -1;
#if KICK
    kicking = true;
    kickDir = dir;
    kickAt = now;
    hscroll(6 * dir);
#endif
    uint8_t pill = dir > 0;
    drawPill(pill, true);  // first: this is the answer to the press
    MARK(5);
    if (oldPill == pill) oldPill = 255;
    if (litPill != 255 && litPill != pill) oldPill = litPill;
    litPill = pill;
    litAt = now;
    if (total > 1) {
      lineStop();
      openIdle();
      page = dir > 0 ? (page >= total ? 1 : page + 1) : (page <= 1 ? total : page - 1);
      dotsMove();
      if (linked) {  // a v3 daemon may not resend an unchanged icon
        sliding = false;
        slideDir = dir;
        iconLen = 0;  // late chunks of the old icon are ignored
        wipeStep = 1;
        wipeDir = dir;
        stepAt = now - 16;
      }
    }
  }
  if (t & T_PILL_E) {
    drawPill(2, true);
    openLit = true;
    openAt = now;
    MARK(9);
  }
  if (t & T_LAUNCH) {
    openAt = now;
    setStatus(1);
  }
  if (t & T_IDLE_E) openIdle();
}

// ----------------------------------------------------------------- strips ----
static const uint8_t STRIP_RUNS[16] PROGMEM = {1, 3, 8, 24, 1, 2, 3, 5,
                                               1, 2, 3, 5,  1, 2, 4, 9};

static void stripByte(uint8_t b, uint16_t &left, uint8_t pal) {
  for (uint8_t i = 0; i < 2; i++, b <<= 4) {
    uint8_t n = b >> 4;
    uint16_t length = pgm_read_byte(&STRIP_RUNS[n]);
    if (length > left) length = left;
    left -= length;
    run(length, pgm_read_word(&TEXT_LEVELS[pal * 4 + (n >> 2)]));
  }
}

static void flashStrip(const uint8_t *data, uint16_t size, uint8_t y, uint8_t h, uint8_t pal) {
  uint16_t left = (uint16_t)BOOT_W * h;
  win(BOOT_X, y, BOOT_W, h);
  while (size--) {
    stripByte(pgm_read_byte(data++), left, pal);
    CHECK();
  }
}

// ------------------------------------------------------------ v3 text ---------
static uint8_t glyphColumn(char c, uint8_t col) {
  if (c < 32 || c > 126) c = '?';
  return pgm_read_byte(&FONT5X7[(uint16_t)(c - 32) * 5 + col]);
}

// The old protocol sends plain text, so it gets the 5x7 font, scaled. Each
// character cell carries its background: nothing is cleared first.
static void textBox(const char *s, uint8_t y, uint8_t h, uint8_t scale, uint16_t color) {
  uint8_t cell = 6 * scale, length = strlen(s);
  if (length > TITLE_W / cell) length = TITLE_W / cell;
  uint16_t width = (uint16_t)length * cell;
  uint16_t x = (320 - width) / 2;
  uint8_t tall = 8 * scale;
  fill(TITLE_X, y, x - TITLE_X, h, C_BG);
  fill(x + width, y, TITLE_X + TITLE_W - x - width, h, C_BG);
  fill(x, y + tall, width, h - tall, C_BG);
  for (uint8_t i = 0; i < length; i++, x += cell) {
    win(x, y, cell, tall);
    for (uint8_t row = 0; row < 8; row++) {
      for (uint8_t repeat = 0; repeat < scale; repeat++) {
        for (uint8_t col = 0; col < 6; col++) {
          bool on = col < 5 && (glyphColumn(s[i], col) >> row & 1);
          run(scale, on ? color : C_BG);
        }
      }
    }
    CHECK();
  }
}

// ------------------------------------------------------------------- OLED ----
#define TW_IDLE 0xFF
#define TW_GO (_BV(TWINT) | _BV(TWEN) | _BV(TWIE))

static uint8_t pg[128];  // one page; the interrupt sends it
static volatile uint8_t twState = TW_IDLE, twIndex;
static uint8_t twPage;
static volatile bool oledOk;
static uint16_t twAt, oledRetryAt;

static const uint8_t OLED_INIT[] PROGMEM = {
    0xAE, 0xD5, 0x80, 0xA8, 0x3F, 0xD3, 0x00, 0x40, 0x8D, 0x14, 0x20, 0x02, 0xA1,
    0xC8, 0xDA, 0x12, 0x81, 0xCF, 0xD9, 0xF1, 0xDB, 0x40, 0xA4, 0xA6, 0xAF};
static const uint8_t OLED_HEAD[7] PROGMEM = {0x80, 0, 0x80, 0x00, 0x80, 0x10, 0x40};

// address, 80 B0|page, 80 00, 80 10, 40, 128 data bytes
ISR(TWI_vect) {
  uint8_t status = TWSR & 0xF8;
  uint8_t s = twState;
  if (status != 0x08 && status != 0x10 && status != 0x18 && status != 0x28) {
    TWCR = _BV(TWINT) | _BV(TWEN) | _BV(TWSTO);  // no display: give up quietly
    twState = TW_IDLE;
    oledOk = false;
    return;
  }
  if (s < 8) {
    TWDR = s == 0 ? 0x78 : (s == 2 ? 0xB0 | twPage : pgm_read_byte(&OLED_HEAD[s - 1]));
    twState = s + 1;
  } else {
    uint8_t i = twIndex;
    if (i & 0x80) {
      TWCR = _BV(TWINT) | _BV(TWEN) | _BV(TWSTO);
      twState = TW_IDLE;
      return;
    }
    TWDR = pg[i];
    twIndex = i + 1;
  }
  TWCR = TW_GO;
}

static bool oledBusy() { return twState != TW_IDLE || (TWCR & _BV(TWSTO)); }

static void pageGo(uint8_t p) {
  if (!oledOk) return;
  twPage = p;
  twState = 0;
  twIndex = 0;
  twAt = millis();
  TWCR = TW_GO | _BV(TWSTA);
}

// Blocking, with a timeout so a stuck bus cannot hang the deck.
static bool twDone(uint8_t expect) {
  uint16_t n = 0;
  while (!(TWCR & _BV(TWINT))) {
    if (++n == 0) return false;
  }
  return !expect || (TWSR & 0xF8) == expect;
}

static bool oledCommand(uint8_t c) {
  TWCR = _BV(TWINT) | _BV(TWEN) | _BV(TWSTA);
  bool ok = twDone(0);
  const uint8_t bytes[3] = {0x78, 0x00, c};
  for (uint8_t i = 0; ok && i < 3; i++) {
    TWDR = bytes[i];
    TWCR = _BV(TWINT) | _BV(TWEN);
    ok = twDone(i ? 0x28 : 0x18);
  }
  TWCR = _BV(TWINT) | _BV(TWEN) | _BV(TWSTO);
  for (uint16_t n = 1; n && (TWCR & _BV(TWSTO)); n++) {
  }
  return ok;
}

static void oledInit() {
  TWCR = 0;
  PORTC |= 0x30;
  TWSR = 0;
  TWBR = 12;  // 400 kHz
  TWCR = _BV(TWEN);
  for (uint8_t i = 0; i < sizeof(OLED_INIT); i++) {
    if (!oledCommand(pgm_read_byte(&OLED_INIT[i]))) return;
  }
  oledOk = true;
}

// ---- small local dashboard: the waiting screen and the v3 "OBS:" line -------
static uint8_t oledDirty, renderPage;
static uint8_t obs;  // bit0 online, 1 rec, 2 paused, 3 stream, 4 cam, 7 seen
static uint32_t obsRecSec, obsStreamSec;
static bool blink;
static uint16_t blinkAt;

static void otext(uint8_t x, uint8_t y, uint8_t scale, const char *s, bool flash) {
  char c;
  for (; (c = flash ? pgm_read_byte(s) : *s); s++) {
    for (uint8_t col = 0; col < 6; col++) {
      uint8_t bits = col < 5 ? glyphColumn(c, col) : 0;
      uint32_t tall = 0;
      for (uint8_t b = 0; b < 7; b++) {
        if (bits >> b & 1) tall |= (uint32_t)((1 << scale) - 1) << (b * scale);
      }
      int8_t shift = (int8_t)y - (int8_t)(renderPage * 8);
      uint8_t part = 0;
      if (shift >= 0 && shift < 8)
        part = tall << shift;
      else if (shift < 0 && shift > -24)
        part = tall >> -shift;
      for (uint8_t i = 0; i < scale; i++, x++) {
        if (x < 128) pg[x] |= part;
      }
    }
    CHECK();
  }
}

static void ocentre(uint8_t y, uint8_t scale, const char *s, bool flash) {
  uint8_t length = flash ? strlen_P(s) : strlen(s);
  int16_t x = (128 - (int16_t)length * 6 * scale + scale) / 2;
  otext(x < 0 ? 0 : x, y, scale, s, flash);
}

static void formatClock(uint32_t seconds, char *p) {
  uint8_t hours = seconds / 3600, minutes = seconds / 60 % 60, secs = seconds % 60;
  if (hours >= 10) *p++ = '0' + hours / 10 % 10;
  if (hours) {
    *p++ = '0' + hours % 10;
    *p++ = ':';
  }
  *p++ = '0' + minutes / 10;
  *p++ = '0' + minutes % 10;
  *p++ = ':';
  *p++ = '0' + secs / 10;
  *p++ = '0' + secs % 10;
  *p = 0;
}

static void scene() {
  if (!(obs & 0x80)) {
    ocentre(14, 2, PSTR("DeckD"), true);
    ocentre(42, 1, PSTR("Waiting for the PC"), true);
    return;
  }
  if (!(obs & 1)) {
    ocentre(14, 2, PSTR("OFFLINE"), true);
    ocentre(42, 1, PSTR("Check OBS WebSocket"), true);
    return;
  }
  bool rec = obs & 2, live = obs & 8;
  const char *mode = (obs & 4) ? PSTR("Paused")
                     : rec     ? PSTR("REC")
                     : live    ? PSTR("LIVE")
                               : PSTR("Ready");
  otext(blink && (rec || live) ? 12 : 0, 0, 2, mode, true);
  if (blink && (rec || live) && renderPage == 0) memset(pg + 1, 0x7C, 6);
  if (obs & 16) otext(110, 4, 1, PSTR("CAM"), true);
  char text[14];
  if (rec || live) {
    formatClock(rec ? obsRecSec : obsStreamSec, text);
    ocentre(24, strlen(text) > 7 ? 2 : 3, text, false);
  }
  if (rec && live) {
    otext(0, 56, 1, PSTR("LIVE"), true);
    formatClock(obsStreamSec, text);
    otext(30, 56, 1, text, false);
  }
}

static void oledTask(uint16_t now) {
  if (twState != TW_IDLE && (uint16_t)(now - twAt) > 20) {  // stuck bus
    TWCR = 0;
    TWCR = _BV(TWEN);
    twState = TW_IDLE;
    oledOk = false;
  }
  if (!oledOk) {
    if ((uint16_t)(now - oledRetryAt) >= 2000 && !linked) {
      oledRetryAt = now;
      oledInit();
      if (oledOk) oledDirty = 0xFF;
    } else if ((uint16_t)(now - oledRetryAt) >= 2000) {
      oledRetryAt = now;
      oledInit();
    }
    return;
  }
  if ((obs & 1) && (obs & 10) && (uint16_t)(now - blinkAt) >= 500) {
    blinkAt = now;
    blink = !blink;
    oledDirty |= 0x03;
  }
  if (!oledDirty || oledBusy()) return;
  renderPage = 0;
  while (!(oledDirty >> renderPage & 1)) renderPage++;
  oledDirty &= ~(1 << renderPage);
  memset(pg, 0, sizeof(pg));
  scene();
  pageGo(renderPage);
}

// --------------------------------------------------------------- screens -----
// The waiting screen shares the page layout, so switching is a few repaints.
static void waitingScreen() {
  tileClear = false;
  memcpy_P(slot, MARK_RLE, sizeof(MARK_RLE));
  memcpy_P(palette + 1, MARK_PAL, sizeof(MARK_PAL));
  iconLen = 0;
  drawIcon(ICON_REST, INNER_L, INNER_R);
  fill(TITLE_X, TITLE_Y, BOOT_X - TITLE_X, TITLE_H, C_BG);
  fill(BOOT_X + BOOT_W, TITLE_Y, TITLE_X + TITLE_W - BOOT_X - BOOT_W, TITLE_H, C_BG);
  fill(SUB_X, SUB_Y, BOOT_X - SUB_X, SUB_H, C_BG);
  fill(BOOT_X + BOOT_W, SUB_Y, SUB_X + SUB_W - BOOT_X - BOOT_W, SUB_H, C_BG);
  flashStrip(BOOT_TITLE, sizeof(BOOT_TITLE), TITLE_Y, TITLE_H, 0);
  flashStrip(BOOT_SUB, sizeof(BOOT_SUB), SUB_Y, SUB_H, 1);
}

static void goOffline() {
  linked = chrome = false;
  sliding = kicking = dotMoving = openLit = false;
  wipeStep = 0;
  litPill = oldPill = 255;
  lineState = LINE_OFF;
  total = page = 0;
  obs = 0;
  oledDirty = 0xFF;
  hscroll(0);
  fill(16, DOT_Y, 288, DOT_SIZE, C_BG);
  fill(16, LINE_Y, 288, 2, C_BG);
  fill(16, PILL_Y, 288, PILL_H, C_BG);
  waitingScreen();
}

static void showChrome() {
  if (chrome) return;
  chrome = true;
  clearColumns(INNER_L, INNER_R - INNER_L);
  tileClear = true;
  for (uint8_t i = 0; i < 3; i++) drawPill(i, false);
}

static void showPage(uint8_t newPage, uint8_t newTotal, int8_t dir) {
  showChrome();
  if (dir) slideDir = dir;
  if (newTotal != total) {
    total = newTotal;
    page = newPage;
    dotsReset();
  } else if (newPage != page) {
    page = newPage;
    if (dir)
      dotsMove();
    else
      dotsReset();
  } else if (!dotMoving) {
    dotsReset();  // the accent may have changed
  }
}

// ------------------------------------------------------- v3 lines + raw ------
static char line[48];
static uint8_t lineLen;
static uint16_t rawLeft;  // v3 IMG: bytes still to come
static bool rawDraw, rawHalf;
static uint8_t rawHigh, rawColumn, rawRow;

static void startRaw(int n) {
  if (n < 1 || n > 120) return;
  rawLeft = (uint16_t)n * n * 2;
  rawDraw = n == ICON && chrome;
  rawHalf = false;
  rawColumn = rawRow = 0;
  sliding = tileClear = false;
  wipeStep = 0;
  if (rawDraw) win(ICON_X, ICON_Y, ICON, ICON);
  txs(PSTR("RDY\n"));
}

static void rawByte(uint8_t b) {
  rawLeft--;
  if (!rawDraw) return;
  if (!rawHalf) {
    rawHigh = b;
    rawHalf = true;
    return;
  }
  rawHalf = false;
  // The old daemon pads icons with black; show the tile there instead.
  w16(rawHigh | b ? (uint16_t)rawHigh << 8 | b : tileRow(rawRow + ICON_Y - TILE_Y));
  if (++rawColumn == ICON) {
    rawColumn = 0;
    rawRow++;
  }
}

static void handleLine() {
  if (!strcmp_P(line, PSTR("HELLO:4"))) {
    linked = true;
    resync = false;
    credit = 0;
    iconLen = 0;
    sendCap('1');
    return;
  }
  if (!strcmp_P(line, PSTR("BYE"))) {
    goOffline();
    return;
  }
  if (resync) return;
  if (!strncmp_P(line, PSTR("PAGE:"), 5)) {
    const char *bar = strchr(line, '|');
    if (bar) showPage(atoi(line + 5), atoi(bar + 1), 0);
  } else if (!strncmp_P(line, PSTR("TFT:"), 4)) {
    char *title = line + 4;
    char *sub = strchr(title, '|');
    if (sub) *sub++ = 0;
    showChrome();
    bool warn = sub && (!strncmp_P(sub, PSTR("Launching"), 9) || !strncmp_P(sub, PSTR("OBS offline"), 11) ||
                        !strncmp_P(sub, PSTR("OBS error"), 9) || !strncmp_P(sub, PSTR("PAUSED"), 6));
    textBox(title, TITLE_Y, TITLE_H, strlen(title) > TITLE_W / 18 ? 2 : 3,
            pgm_read_word(&TEXT_LEVELS[3]));
    textBox(sub ? sub : "", SUB_Y, SUB_H, 2, pgm_read_word(&TEXT_LEVELS[warn ? 11 : 7]));
  } else if (!strncmp_P(line, PSTR("OBS:"), 4)) {
    uint32_t value[7];
    const char *p = line + 4;
    for (uint8_t i = 0; i < 7; i++) {
      if (!p) return;
      value[i] = atol(p);
      p = strchr(p, '|');
      if (p) p++;
    }
    obs = 0x80 | (value[0] ? 1 : 0) | (value[1] ? 2 : 0) | (value[2] ? 4 : 0) |
          (value[4] ? 8 : 0) | (value[6] ? 16 : 0);
    obsRecSec = value[3];
    obsStreamSec = value[5];
    oledDirty = 0xFF;
  } else if (!strncmp_P(line, PSTR("IMG:"), 4)) {
    startRaw(atoi(line + 4));
  }
}

static void lineByte(uint8_t c) {
  if (c == '\n') {
    line[lineLen] = 0;
    if (lineLen) handleLine();
    lineLen = 0;
  } else if (c != '\r' && lineLen < sizeof(line) - 1) {
    line[lineLen++] = c;
  }
}

// ----------------------------------------------------------------- frames ----
// Frame: 0x80|type, len, payload, crc8. It is acted on only once it is whole
// and the CRC matches, and it stays in the ring meanwhile (no extra buffer).
static const uint8_t LENGTHS[12][2] PROGMEM = {
    {1, 0}, {1, 0}, {6, 6}, {4, 30}, {1, 128}, {8, 8},
    {7, 128}, {2, 129}, {1, 1}, {1, 0}, {1, 0}, {1, 4}};  // {min, max}

#define AT(i) rxBuf[(uint8_t)(rxTail + (i))]

static uint16_t at16(uint8_t i) { return AT(i) | (uint16_t)AT(i + 1) << 8; }
static uint16_t at16be(uint8_t i) { return (uint16_t)AT(i) << 8 | AT(i + 1); }

static void bad() {
  if (!resync) {  // one NAK per incident
    resync = true;
    txs(PSTR("NAK\n"));
  }
  consume(1);
}

static void dispatch(uint8_t type, uint8_t n) {
  // payload is AT(2) .. AT(2 + n - 1)
  if (type == F_PAGE) {
    accent = at16be(6);
    showPage(AT(2), AT(3), (int8_t)AT(4));
  } else if (type == F_ICON_BEGIN) {
    uint16_t length = at16(2);
    sliding = false;
    iconLen = length <= SLOT ? length : 0;
    iconGot = 0;
    for (uint8_t i = 1, q = 4; q + 1 < n + 2 && i < 15; i++, q += 2) palette[i] = at16be(q);
  } else if (type == F_ICON_DATA) {
    if (!iconLen) return;
    for (uint8_t q = 2; q < n + 2 && iconGot < iconLen; q++) slot[iconGot++] = AT(q);
    if (iconGot == iconLen) {
      iconLen = 0;
      if (chrome) iconReady();
    }
  } else if (type == F_FILL) {
    uint16_t x = at16(2), w = at16(5);
    uint8_t y = AT(4), h = AT(7);
    if (x < 320 && w <= 320 - x && y < 240 && h <= 240 - y) fill(x, y, w, h, at16be(8));
  } else if (type == F_STRIP) {
    uint8_t y = AT(2), w = AT(5), rows = AT(6), pal = AT(7) & 3;
    uint16_t x = at16(3), left = (uint16_t)w * rows;
    if (!left || x >= 320 || x + w > 320 || y + rows > 240) return;
    showChrome();
    win(x, y, w, rows);
    for (uint8_t q = 8; q < n + 2; q++) {
      stripByte(AT(q), left, pal);
      CHECK();
      // This text belongs to the page just left; the PC sends the new one.
      if ((todo & (T_LEFT | T_RIGHT)) && total > 1) break;
    }
  } else if (type == F_OLED) {
    uint8_t head = AT(2), i = 0, q = 3, end = n + 2;
    if (head & 0x80) {  // packbits
      while (q < end && i < 128) {
        uint8_t count = (AT(q) & 0x7F) + 1;
        bool repeat = AT(q) & 0x80;
        q++;
        while (count-- && i < 128) {
          pg[i++] = AT(q);
          if (!repeat) q++;
        }
        if (repeat) q++;
      }
    } else {
      while (q < end && i < 128) pg[i++] = AT(q++);
    }
    oledDirty = 0;
    obs = 0;  // the PC draws the OLED now
    pageGo(head & 7);
  } else if (type == F_STATUS) {
    setStatus(AT(2));
  } else if (type == F_PING) {
    txs(PSTR("PONG\n"));
  }
}

static void frames() {
  uint8_t budget = 8;  // then let the animation have its turn
  while (avail()) {
    CHECK();
    if (rawLeft) {
      rawByte(AT(0));
      consume(1);
      continue;
    }
    uint8_t first = AT(0);
    if (!(first & 0x80)) {
      consume(1);
      lineByte(first);
      continue;
    }
    if (lineLen) {  // a frame never interrupts a line: a header byte was lost
      lineLen = 0;
      if (!resync) {
        resync = true;
        txs(PSTR("NAK\n"));
      }
    }
    if (avail() < 2) return;
    uint8_t type = first & 0x7F, n = AT(1);
    if (type > 11 || n < pgm_read_byte(&LENGTHS[type][0]) || n > pgm_read_byte(&LENGTHS[type][1])) {
      bad();
      continue;
    }
    if (avail() < n + 3) return;
    if (type == F_OLED && oledBusy()) return;  // credits hold the PC back
    uint8_t crc = 0;
    for (uint8_t i = 0; i < n + 2; i++) crc = _crc8_ccitt_update(crc, AT(i));
    if (crc != AT(n + 2)) {
      bad();
      continue;
    }
    resync = false;
    dispatch(type, n);
    consume(n + 3);
    if (todo || !--budget) return;
  }
}

// ------------------------------------------------------------------ main -----
static uint8_t seenHead;
static uint16_t rxAt;

void setup() {
  UBRR0 = 7;  // 250000 baud at 16 MHz, double speed
  UCSR0A = _BV(U2X0);
  UCSR0C = _BV(UCSZ01) | _BV(UCSZ00);
  UCSR0B = _BV(RXCIE0) | _BV(RXEN0) | _BV(TXEN0);

  DDRB |= PIN_CS | PIN_DC | PIN_RST | _BV(PB3) | _BV(PB5);
  PORTD |= BTN_MASK;  // pull-ups
  PCICR |= _BV(PCIE2);
  PCMSK2 |= BTN_MASK;

  SPCR = _BV(SPE) | _BV(MSTR);
  SPSR = _BV(SPI2X);
  PORTB |= PIN_RST | PIN_CS;
  delay(5);
  PORTB &= ~PIN_RST;
  delay(1);
  PORTB |= PIN_RST;
  delay(120);
  PORTB &= ~PIN_CS;
  PORTB |= PIN_DC;
  cmd(0x11);  // sleep out
  delay(120);
  cmd(0x3A);
  spiw(0x55);  // 16 bit colour
  cmd(0x36);
  spiw(0xA0);  // landscape 320x240
  cmd(0x21);   // this panel wants inversion on
  cmd(0x33);   // the whole height scrolls (used for the kick)
  w16(0);
  w16(320);
  w16(0);
  cmd(0x13);

  fill(0, 0, 320, 240, C_BG);
  drawTile();
  waitingScreen();
  cmd(0x29);  // display on, already painted

  oledInit();
  oledDirty = 0xFF;
  sendCap('0');
}

void loop() {
  keys();  // also re-reads after the debounce lock, and times the long press
  if (todo && !rawLeft) buttons();
  frames();
  if (todo && !rawLeft) return;  // a press arrived: show it before animating
  uint16_t now = millis();

  // One snapshot: a byte landing between two reads of rxHead must not look like
  // an old half frame.
  uint8_t head = rxHead;
  if (head != seenHead) {
    seenHead = head;
    rxAt = now;
  } else {
    uint16_t quiet = now - rxAt;
    if (rawLeft) {
      if (quiet > 500) rawLeft = 0;  // the PC gave up mid image
    } else if (head != rxTail && quiet > 60 && !oledBusy()) {
      rxTail = head;  // half a frame that will never complete
      credit = 0;
      lineLen = 0;
      resync = true;
      txs(PSTR("NAK\n"));
      rxAt = now;
    } else if (linked && quiet > 13000) {  // the daemon pings every 5 s
      goOffline();
      sendCap('0');
    }
  }
  if (rawLeft) return;  // no drawing inside an open v3 image window

  bool stepped = false;
  if ((uint16_t)(now - stepAt) >= 16) {
    stepAt = now;
    stepped = sliding || wipeStep;
    animate(millis());
  }
  if (!stepped) {  // pills go idle between icon frames
    if (oldPill != 255 && drawPill(oldPill, false)) oldPill = 255;
    if (litPill != 255 && (uint16_t)(millis() - litAt) >= 120 && drawPill(litPill, false)) litPill = 255;
    if (openLit && lineState == LINE_OFF && !(held & 8) &&
        (uint16_t)(millis() - openAt) >= (linked ? 1500 : 400)) {
      openIdle();
    }
  }
  oledTask(millis());
}

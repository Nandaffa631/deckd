// Stream deck Nano firmware v3: terminal bodoh + tampilan icon + UI TFT.
// Nano ke PC : BTN:L / BTN:E / BTN:R, dan RDY (siap terima gambar)
// PC ke Nano : PAGE:<page>|<total>
//              TFT:<title>|<subtitle>
//              OBS:<online>|<rec>|<paused>|<recSec>|<stream>|<streamSec>|<cam>
//              IMG:<n>  -> tunggu RDY -> kirim n*n*2 byte RGB565 big-endian
// Library: Adafruit GFX, Adafruit SSD1306, Adafruit ST7735 and ST7789 Library
//
// Baud ini harus sama dengan "baud:" di deckd/config.yaml (250000).

#include <SPI.h>
#include <Wire.h>
#include <stdlib.h>
#include <string.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>

// Pake setting yang sama persis kayak test code yang udah jalan
#define USE_ST7789 1   // 1 = ST7789, 0 = ST7735

#if USE_ST7789
  #include <Adafruit_ST7789.h>
#else
  #include <Adafruit_ST7735.h>
#endif

#define TFT_CS   10
#define TFT_DC    9
#define TFT_RST   8
#define OLED_ADDR 0x3C
#define TITLE_SIZE 3   // kecilin ke 2 kalo layar TFT-nya sempit
#define SUB_SIZE   2
#define ICON_SIZE 64   // harus sama dengan ukuran icon di PC
#define ICON_Y    40
#define ICON_PANEL_SIZE 88
#define ICON_PANEL_Y    (ICON_Y - 12)

// Palet RGB565 biar tampilan TFT konsisten.
#define RGB565(r, g, b) \
  ((uint16_t)(((r & 0xF8) << 8) | ((g & 0xFC) << 3) | ((b) >> 3)))
#define C_BG      RGB565(8, 12, 17)
#define C_PANEL   RGB565(17, 26, 34)
#define C_BORDER  RGB565(35, 49, 64)
#define C_TEXT    RGB565(242, 245, 247)
#define C_MUTED   RGB565(122, 138, 153)
#define C_ACCENT  RGB565(79, 209, 197)
#define C_WARN    RGB565(246, 173, 85)

const uint8_t BTN_PINS[3] = {2, 3, 4};
const char    BTN_CODE[3] = {'L', 'E', 'R'};
bool          lastLevel[3] = {HIGH, HIGH, HIGH};
unsigned long lastChange[3] = {0, 0, 0};

// OLED 128x64 tanpa framebuffer 1 KB: render per page (8 x 128 byte).
// Ini penting karena ATmega328 cuma punya 2 KB SRAM; buffer penuh bikin
// malloc() gagal dan OLED tetap menampilkan gambar lama.
class PageOLED : public Adafruit_GFX {
 public:
  explicit PageOLED(uint8_t address)
      : Adafruit_GFX(128, 64), addr(address), page(0) {}

  bool begin() {
    Wire.begin();
    delay(20);
    Wire.beginTransmission(addr);
    Wire.write(0x00);
    Wire.write(SSD1306_DISPLAYOFF);
    if (Wire.endTransmission() != 0) return false;

    static const uint8_t init[] PROGMEM = {
      SSD1306_DISPLAYOFF,
      SSD1306_SETDISPLAYCLOCKDIV, 0x80,
      SSD1306_SETMULTIPLEX, 0x3F,
      SSD1306_SETDISPLAYOFFSET, 0x00,
      SSD1306_SETSTARTLINE | 0x00,
      SSD1306_CHARGEPUMP, 0x14,
      SSD1306_MEMORYMODE, 0x02,
      SSD1306_SEGREMAP | 0x01,
      SSD1306_COMSCANDEC,
      SSD1306_SETCOMPINS, 0x12,
      SSD1306_SETCONTRAST, 0xCF,
      SSD1306_SETPRECHARGE, 0xF1,
      SSD1306_SETVCOMDETECT, 0x40,
      SSD1306_DISPLAYALLON_RESUME,
      SSD1306_NORMALDISPLAY,
      SSD1306_DISPLAYON
    };
    for (uint8_t i = 0; i < sizeof(init); i++) {
      cmd(pgm_read_byte(&init[i]));
    }
    clear();
    return true;
  }

  void clear() {
    memset(buf, 0, sizeof(buf));
    for (uint8_t p = 0; p < 8; p++) flushPage(p);
  }

  void flushPage(uint8_t p) {
    cmd(0xB0 | p);
    cmd(0x00);
    cmd(0x10);
    for (uint8_t start = 0; start < 128; start += 16) {
      Wire.beginTransmission(addr);
      Wire.write(0x40);
      for (uint8_t i = 0; i < 16; i++) Wire.write(buf[start + i]);
      Wire.endTransmission();
    }
  }

  void drawPixel(int16_t x, int16_t y, uint16_t color) override {
    if (x < 0 || x >= 128 || y < 0 || y >= 64) return;
    if ((uint8_t)(y >> 3) != page) return;
    uint8_t mask = (uint8_t)1 << (y & 7);
    if (color) buf[x] |= mask;
    else buf[x] &= ~mask;
  }

  uint8_t page;
  uint8_t buf[128];

 private:
  uint8_t addr;
  void cmd(uint8_t c) {
    Wire.beginTransmission(addr);
    Wire.write(0x00);
    Wire.write(c);
    Wire.endTransmission();
  }
};

PageOLED oled(OLED_ADDR);
#if USE_ST7789
  Adafruit_ST7789 tft(TFT_CS, TFT_DC, TFT_RST);
#else
  Adafruit_ST7735 tft(TFT_CS, TFT_DC, TFT_RST);
#endif

bool oledOk = false;
char line[48];
uint8_t lineLen = 0;
int lastPage = 0;
int lastTotal = 0;

// state dashboard OBS di OLED
#define OLED_W 128
bool obsHaveData = false;
bool obsOnline = false;
bool obsRec = false;
bool obsPaused = false;
bool obsStream = false;
bool obsCam = false;
unsigned long obsRecSec = 0;
unsigned long obsStreamSec = 0;
bool obsBlinkOn = true;
unsigned long obsBlinkAt = 0;
unsigned long oledRetryAt = 0;

// state penerimaan gambar
uint16_t imgLeft = 0;       // sisa byte
bool imgDraw = false;       // false = buang saja (ukuran tidak cocok)
bool haveHi = false;
uint8_t hiByte = 0;
unsigned long imgLast = 0;

// Buffer pixel: kirim 32 pixel sekaligus biar transfer lebih cepat.
uint16_t pxBuf[32];
uint8_t pxCount = 0;

// State layar agar update TFT bersifat parsial (tanpa wipe penuh).
bool frameDrawn = false;
char drawnTitle[20] = "";
char drawnSub[24] = "";
int drawnPage = 0;
int drawnTotal = 0;
bool drawnSubWarn = false;

int16_t textWidth(const char* text, uint8_t size) {
  return (int16_t)strlen(text) * 6 * size - size;
}

void drawCentered(const char* text, int16_t y, uint8_t size, uint16_t color) {
  if (!text || !text[0]) return;
  tft.setTextSize(size);
  tft.setTextColor(color);
  int16_t x = (tft.width() - textWidth(text, size)) / 2;
  if (x < 0) x = 0;
  tft.setCursor(x, y);
  tft.print(text);
}

void drawCenteredInRect(const char* text, int16_t x, int16_t y,
                        int16_t w, int16_t h, uint8_t size, uint16_t color) {
  int16_t tx = x + (w - textWidth(text, size)) / 2;
  int16_t ty = y + (h - 8 * size) / 2;
  tft.setTextSize(size);
  tft.setTextColor(color);
  tft.setCursor(tx, ty);
  tft.print(text);
}

void rememberPage(const char* sub) {
  uint8_t i = 0;
  int page = 0;
  int total = 0;
  while (sub[i] >= '0' && sub[i] <= '9') {
    page = page * 10 + (sub[i] - '0');
    i++;
  }
  if (i == 0 || sub[i] != '/') return;
  i++;
  uint8_t start = i;
  while (sub[i] >= '0' && sub[i] <= '9') {
    total = total * 10 + (sub[i] - '0');
    i++;
  }
  if (i == start || total < 1) {
    lastPage = 0;
    lastTotal = 0;
    return;
  }
  lastPage = page;
  lastTotal = total;
}

void drawPageDots() {
  if (lastTotal < 2 || lastTotal > 12) return;
  const int16_t gap = 10;
  int16_t width = lastTotal * gap - 4;
  int16_t x = (tft.width() - width) / 2;
  int16_t y = tft.height() - 56;
  for (int i = 0; i < lastTotal; i++) {
    int16_t cx = x + i * gap + 2;
    if (i + 1 == lastPage) {
      tft.fillCircle(cx, y, 3, C_ACCENT);
    } else {
      tft.drawCircle(cx, y, 3, C_BORDER);
    }
  }
}

void drawPill(int16_t x, const char* text, bool primary) {
  const int16_t y = tft.height() - 42;
  const int16_t w = 88;
  const int16_t h = 32;
  if (primary) {
    tft.fillRoundRect(x, y, w, h, 9, C_ACCENT);
    drawCenteredInRect(text, x, y, w, h, 1, C_BG);
  } else {
    tft.fillRoundRect(x, y, w, h, 9, C_PANEL);
    tft.drawRoundRect(x, y, w, h, 9, C_BORDER);
    drawCenteredInRect(text, x, y, w, h, 1, C_MUTED);
  }
}

void drawPillPressed(int16_t x, const char* text) {
  const int16_t y = tft.height() - 42;
  const int16_t w = 88;
  const int16_t h = 32;
  // Pressed state: filled accent like a "pill" highlight.
  tft.fillRoundRect(x, y, w, h, 9, C_ACCENT);
  drawCenteredInRect(text, x, y, w, h, 1, C_BG);
}

void drawPillLaunch() {
  const int16_t y = tft.height() - 42;
  // Launch feedback: slightly darker accent so press feels tactile.
  tft.fillRoundRect(216, y, 88, 32, 9, RGB565(45, 160, 150));
  drawCenteredInRect("OPEN", 216, y, 88, 32, 1, C_BG);
}

void drawButtonHints() {
  drawPill(16,  "< PREV", false);
  drawPill(116, "NEXT >", false);
  drawPill(216, "OPEN",   true);
}

void drawIconPanelPlaceholder() {
  // Hanya area panel icon (88x88), bukan full screen.
  int16_t cardX = (tft.width() - ICON_PANEL_SIZE) / 2;
  tft.fillRoundRect(cardX, ICON_PANEL_Y, ICON_PANEL_SIZE,
                    ICON_PANEL_SIZE, 14, 0x0000);
  tft.drawRoundRect(cardX, ICON_PANEL_Y, ICON_PANEL_SIZE,
                    ICON_PANEL_SIZE, 14, C_BORDER);
  int16_t cx = tft.width() / 2;
  int16_t cy = ICON_Y + ICON_SIZE / 2;
  for (int8_t i = -1; i <= 1; i++) {
    tft.fillCircle(cx + i * 16, cy, 3, C_BORDER);
  }
}

void drawStaticFrame() {
  tft.fillScreen(C_BG);
  tft.fillRect(0, 0, tft.width(), 3, C_ACCENT);

  // Brand kecil di atas.
  tft.setTextSize(1);
  tft.setTextColor(C_MUTED);
  tft.setCursor(12, 14);
  tft.print(F("DECK"));
  tft.fillCircle(tft.width() - 15, 18, 3, C_ACCENT);

  drawIconPanelPlaceholder();
  drawButtonHints();
}

void clearTitleArea() {
  // Mencakup title size 3 (y 124, h 24) dan size 2 (y 128, h 16).
  tft.fillRect(0, 122, tft.width(), 30, C_BG);
}

void clearSubtitleArea() {
  // Subtitle size 2 di y 154 (h 16).
  tft.fillRect(0, 152, tft.width(), 20, C_BG);
}

void clearDotsArea() {
  // Dots di y = height-56, radius 3.
  int16_t y = tft.height() - 56;
  tft.fillRect(0, y - 6, tft.width(), 14, C_BG);
}

void setPage(const char* payload) {
  int page = atoi(payload);
  const char* sep = strchr(payload, '|');
  int total = sep ? atoi(sep + 1) : 0;
  if (page >= 1 && total >= 1) {
    lastPage = page;
    lastTotal = total;
  } else {
    lastPage = 0;
    lastTotal = 0;
  }
}

void drawTft(const char* title, const char* sub) {
  rememberPage(sub);

  bool warn = sub && sub[0] && (
      strncmp(sub, "Launching", 9) == 0 ||
      strncmp(sub, "OBS offline", 11) == 0 ||
      strncmp(sub, "OBS error", 9) == 0 ||
      strncmp(sub, "PAUSED", 6) == 0);

  if (!frameDrawn) {
    drawStaticFrame();
    frameDrawn = true;
    drawnTitle[0] = 0;
    drawnSub[0] = 0;
    drawnPage = 0;
    drawnTotal = 0;
    drawnSubWarn = false;
  }

  // Judul: hanya redraw kalau berubah.
  if (strcmp(title, drawnTitle) != 0) {
    clearTitleArea();
    uint8_t titleSize = TITLE_SIZE;
    if (textWidth(title, titleSize) > tft.width() - 24) titleSize = 2;
    int16_t titleY = (titleSize == TITLE_SIZE) ? 124 : 128;
    drawCentered(title, titleY, titleSize, C_TEXT);
    strncpy(drawnTitle, title, sizeof(drawnTitle) - 1);
    drawnTitle[sizeof(drawnTitle) - 1] = 0;
  }

  // Subtitle: hanya redraw kalau teks atau warna berubah.
  const char* safeSub = (sub && sub[0]) ? sub : "";
  bool subChanged = (strcmp(safeSub, drawnSub) != 0) || (warn != drawnSubWarn);
  if (subChanged) {
    clearSubtitleArea();
    if (safeSub[0]) {
      drawCentered(safeSub, 154, SUB_SIZE, warn ? C_WARN : C_ACCENT);
    }
    strncpy(drawnSub, safeSub, sizeof(drawnSub) - 1);
    drawnSub[sizeof(drawnSub) - 1] = 0;
    drawnSubWarn = warn;
  }

  // Page dots: hanya redraw kalau berubah.
  if (lastPage != drawnPage || lastTotal != drawnTotal) {
    clearDotsArea();
    drawPageDots();
    drawnPage = lastPage;
    drawnTotal = lastTotal;
  }

  // Bersihkan panel icon ke placeholder (tanpa wipe full screen) supaya
  // icon lama tidak nyangkut kalau halaman ini tidak punya icon. Jika IMG
  // menyusul, startImg() akan menggambar langsung di atas panel ini.
  drawIconPanelPlaceholder();
}

void oledCentered(const char* text, int16_t y, uint8_t size) {
  int16_t w = (int16_t)strlen(text) * 6 * size - size;
  int16_t x = (OLED_W - w) / 2;
  if (x < 0) x = 0;
  oled.setTextSize(size);
  oled.setTextColor(SSD1306_WHITE);
  oled.setCursor(x, y);
  oled.print(text);
}

void formatClock(unsigned long seconds, char* out) {
  unsigned long hours = seconds / 3600;
  unsigned long minutes = (seconds / 60) % 60;
  unsigned long secs = seconds % 60;
  char* p = out;
  if (hours > 0) {
    if (hours >= 10) *p++ = '0' + (hours / 10) % 10;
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

void drawObsBadge(int16_t x, const char* text, bool active) {
  int16_t w = (int16_t)strlen(text) * 6 + 8;
  if (active) {
    oled.fillRoundRect(x, 1, w, 10, 3, SSD1306_WHITE);
    oled.setTextColor(SSD1306_BLACK);
  } else {
    oled.drawRoundRect(x, 1, w, 10, 3, SSD1306_WHITE);
    oled.setTextColor(SSD1306_WHITE);
  }
  oled.setTextSize(1);
  oled.setCursor(x + 4, 2);
  oled.print(text);
}

void drawObsTop() {
  oled.setTextSize(1);
  oled.setTextColor(SSD1306_WHITE);
  oled.setCursor(0, 2);
  oled.print(F("OBS"));
  if (obsOnline) {
    oled.fillCircle(27, 5, 2, SSD1306_WHITE);
  } else {
    oled.drawCircle(27, 5, 2, SSD1306_WHITE);
  }

  const char* labels[3] = {"REC", "LIVE", "CAM"};
  bool states[3] = {
    obsOnline && obsRec,
    obsOnline && obsStream,
    obsOnline && obsCam
  };
  int16_t widths[3];
  int16_t total = 6;   // dua celah @3 px
  for (uint8_t i = 0; i < 3; i++) {
    widths[i] = (int16_t)strlen(labels[i]) * 6 + 8;
    total += widths[i];
  }
  int16_t x = OLED_W - total - 2;
  for (uint8_t i = 0; i < 3; i++) {
    drawObsBadge(x, labels[i], states[i]);
    x += widths[i] + 3;
  }
  oled.drawFastHLine(0, 13, OLED_W, SSD1306_WHITE);
}

void drawObsScene() {
  drawObsTop();

  if (!obsHaveData) {
    oledCentered("LINK", 18, 3);
    oledCentered("waiting for deckd", 44, 1);
    oledCentered("USB SERIAL", 55, 1);
    return;
  }

  if (!obsOnline) {
    oledCentered("OFFLINE", 21, 2);
    oledCentered("Check OBS WebSocket", 43, 1);
    oledCentered("Tools > WebSocket", 55, 1);
    return;
  }

  const char* mode;
  if (obsPaused) mode = "PAUSE";
  else if (obsRec) mode = "REC";
  else if (obsStream) mode = "LIVE";
  else mode = "READY";
  int16_t modeW = (int16_t)strlen(mode) * 6 * 3 - 3;
  int16_t x = (OLED_W - (modeW + 14)) / 2;
  if (x < 2) x = 2;
  oled.setTextSize(3);
  oled.setTextColor(SSD1306_WHITE);
  oled.setCursor(x + 14, 16);
  oled.print(mode);

  bool pulse = (obsRec || obsStream) && !obsBlinkOn;
  if (pulse) {
    oled.drawCircle(x + 4, 28, 5, SSD1306_WHITE);
  } else {
    oled.fillCircle(x + 4, 28, 3, SSD1306_WHITE);
  }

  char clock[12];
  if (obsRec) {
    formatClock(obsRecSec, clock);
  } else if (obsStream) {
    formatClock(obsStreamSec, clock);
  } else {
    clock[0] = 0;
  }
  if (clock[0]) {
    oledCentered(clock, 40, 2);
  } else {
    oledCentered("OBS connected", 43, 1);
  }

  char footer[28];
  if (obsRec && obsStream) {
    char live[12];
    formatClock(obsStreamSec, live);
    strcpy(footer, "LIVE ");
    strcat(footer, live);
  } else if (obsRec) {
    if (obsPaused) strcpy(footer, "PAUSED");
    else if (obsCam) strcpy(footer, "RECORDING + CAM");
    else strcpy(footer, "RECORDING");
  } else if (obsStream) {
    strcpy(footer, obsCam ? "STREAMING + CAM" : "STREAMING");
  } else {
    strcpy(footer, "AWAITING ACTION");
  }
  oledCentered(footer, 56, 1);
}

void drawObsScreen() {
  if (!oledOk) return;
  for (uint8_t p = 0; p < 8; p++) {
    oled.page = p;
    memset(oled.buf, 0, sizeof(oled.buf));
    drawObsScene();
    oled.flushPage(p);
  }
}

void setObs(const char* payload) {
  long values[7];
  uint8_t count = 0;
  const char* cursor = payload;
  while (count < 7 && cursor && *cursor) {
    values[count++] = atol(cursor);
    cursor = strchr(cursor, '|');
    if (cursor) cursor++;
  }
  if (count < 7) return;
  obsOnline = values[0] != 0;
  obsRec = values[1] != 0;
  obsPaused = values[2] != 0;
  obsRecSec = values[3] < 0 ? 0 : (unsigned long)values[3];
  obsStream = values[4] != 0;
  obsStreamSec = values[5] < 0 ? 0 : (unsigned long)values[5];
  obsCam = values[6] != 0;
  obsHaveData = true;
  drawObsScreen();
}

void flushImg() {
  if (imgDraw && pxCount > 0) {
    tft.writePixels(pxBuf, pxCount);
    pxCount = 0;
  }
}

void endImg() {
  if (imgDraw) {
    flushImg();
    tft.endWrite();
  }
  imgLeft = 0;
  imgDraw = false;
  haveHi = false;
  pxCount = 0;
}

void startImg(int n) {
  if (n < 1 || n > 120) return;
  imgLeft = (uint16_t)(n * n * 2);
  imgDraw = (n == ICON_SIZE);
  haveHi = false;
  pxCount = 0;
  if (imgDraw) {
    // Bersihkan hanya panel icon lalu stream pixel langsung ke layar.
    drawIconPanelPlaceholder();
    tft.startWrite();
    tft.setAddrWindow((tft.width() - n) / 2, ICON_Y, n, n);
  }
  imgLast = millis();
  Serial.println(F("RDY"));
}

void feedImg(uint8_t b) {
  imgLast = millis();
  if (!haveHi) {
    hiByte = b;
    haveHi = true;
  } else {
    haveHi = false;
    if (imgDraw) {
      pxBuf[pxCount++] = ((uint16_t)hiByte << 8) | b;
      if (pxCount >= sizeof(pxBuf) / sizeof(pxBuf[0])) flushImg();
    }
  }
  if (--imgLeft == 0) endImg();
}

void handleLine() {
  if (strncmp(line, "PAGE:", 5) == 0) {
    setPage(line + 5);
  } else if (strncmp(line, "TFT:", 4) == 0) {
    char* title = line + 4;
    char* sub = strchr(title, '|');
    if (sub) { *sub = 0; sub++; } else { sub = (char*)""; }
    drawTft(title, sub);
  } else if (strncmp(line, "OBS:", 4) == 0) {
    setObs(line + 4);
  } else if (strncmp(line, "IMG:", 4) == 0) {
    startImg(atoi(line + 4));
  }
  // baris lain diabaikan
}

void pumpSerial() {
  while (Serial.available()) {
    uint8_t b = Serial.read();
    if (imgLeft > 0) { feedImg(b); continue; }
    char c = (char)b;
    if (c == '\r') continue;
    if (c == '\n') {
      line[lineLen] = 0;
      if (lineLen > 0) handleLine();
      lineLen = 0;
    } else if (lineLen < sizeof(line) - 1) {
      line[lineLen++] = c;
    }
  }
}

void animPumpDelay(unsigned long ms) {
  unsigned long end = millis() + ms;
  while ((long)(end - millis()) > 0) {
    pumpSerial();
  }
}

void drawDotsWithActive(int activePage, int total) {
  if (total < 2 || total > 12) return;
  const int16_t gap = 10;
  int16_t width = total * gap - 4;
  int16_t x = (tft.width() - width) / 2;
  int16_t y = tft.height() - 56;
  for (int i = 0; i < total; i++) {
    int16_t cx = x + i * gap + 2;
    if (i + 1 == activePage) {
      tft.fillCircle(cx, y, 4, C_ACCENT);
    } else {
      tft.drawCircle(cx, y, 3, C_BORDER);
    }
  }
}

void animateNav(int dir) {
  // dir: -1 = left, +1 = right
  if (dir < 0) {
    drawPillPressed(16, "< PREV");
  } else {
    drawPillPressed(116, "NEXT >");
  }

  // Smooth pill slide on dots.
  if (lastTotal >= 2 && lastTotal <= 12 && lastPage >= 1) {
    int target = lastPage + dir;
    if (target < 1) target = lastTotal;
    if (target > lastTotal) target = 1;

    const int16_t gap = 10;
    int16_t width = lastTotal * gap - 4;
    int16_t baseX = (tft.width() - width) / 2;
    int16_t y = tft.height() - 56;
    int16_t fromX = baseX + (lastPage - 1) * gap + 2;
    int16_t toX = baseX + (target - 1) * gap + 2;

    // 3-frame slide of the active dot/pill.
    for (uint8_t step = 1; step <= 3; step++) {
      clearDotsArea();
      for (int i = 0; i < lastTotal; i++) {
        int16_t cx = baseX + i * gap + 2;
        if (i + 1 == lastPage || i + 1 == target) continue;
        tft.drawCircle(cx, y, 3, C_BORDER);
      }
      tft.drawCircle(fromX, y, 3, C_BORDER);
      int16_t cx = fromX + ((toX - fromX) * (int16_t)step) / 3;
      tft.fillRoundRect(cx - 5, y - 4, 10, 8, 4, C_ACCENT);
      animPumpDelay(18);
    }
    clearDotsArea();
    drawDotsWithActive(target, lastTotal);
    drawnPage = target;
    drawnTotal = lastTotal;
  }

  animPumpDelay(40);
  drawButtonHints();
}

void animateEnter() {
  drawPillLaunch();
  // Local launch feedback (host TFT will follow with real status).
  clearSubtitleArea();
  drawCentered("Launching", 152, SUB_SIZE, C_WARN);
  int16_t barW = 120;
  int16_t barX = (tft.width() - barW) / 2;
  int16_t barY = 168;
  tft.drawRoundRect(barX, barY, barW, 4, 2, C_BORDER);
  for (uint8_t step = 1; step <= 6; step++) {
    int16_t fillW = (barW - 4) * step / 6;
    if (fillW < 0) fillW = 0;
    tft.fillRoundRect(barX + 2, barY + 1, fillW, 2, 1, C_ACCENT);
    animPumpDelay(20);
  }
}

void setup() {
  Serial.begin(250000);
  for (uint8_t i = 0; i < 3; i++) pinMode(BTN_PINS[i], INPUT_PULLUP);

  oledOk = oled.begin();
  Wire.setClock(400000);   // biar update OLED lebih cepat
#if USE_ST7789
  tft.init(240, 320);
#else
  tft.initR(INITR_BLACKTAB);
#endif
  tft.setRotation(1);

  drawTft("Deck", "Waiting for PC");
  drawObsScreen();
}

void loop() {
  unsigned long now = millis();

  // tombol: kirim sekali pas ditekan
  for (uint8_t i = 0; i < 3; i++) {
    bool level = digitalRead(BTN_PINS[i]);
    if (level != lastLevel[i] && now - lastChange[i] > 30) {
      lastChange[i] = now;
      lastLevel[i] = level;
      if (level == LOW) {
        char code = BTN_CODE[i];
        if (code == 'E') {
          // Kirim dulu biar aksi launch mulai segera, lalu animasi lokal.
          Serial.print(F("BTN:"));
          Serial.println(code);
          animateEnter();
        } else {
          // Animasi pill/dot dulu (pendek), lalu kirim ke PC.
          if (code == 'L') animateNav(-1);
          else if (code == 'R') animateNav(1);
          Serial.print(F("BTN:"));
          Serial.println(code);
        }
      }
    }
  }

  // terima dari PC
  pumpSerial();

  // OLED kadang gagal init saat boot; coba lagi tanpa restart Nano.
  if (!oledOk && now - oledRetryAt >= 2000) {
    oledRetryAt = now;
    oledOk = oled.begin();
    if (oledOk) drawObsScreen();
  }

  // blink dot OBS tanpa ganggu transfer gambar
  if (now - obsBlinkAt >= 500) {
    obsBlinkAt = now;
    obsBlinkOn = !obsBlinkOn;
    if (oledOk && imgLeft == 0 && obsHaveData && obsOnline &&
        (obsRec || obsStream)) {
      drawObsScreen();
    }
  }

  // gambar macet (PC putus di tengah): nyerah biar ga nyangkut
  if (imgLeft > 0 && millis() - imgLast > 500) endImg();
}

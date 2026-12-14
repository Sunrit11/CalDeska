#include <LiquidCrystal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

// Wiring: RS=12, E=11, D4=5, D5=4, D6=3, D7=2
LiquidCrystal lcd(12, 11, 5, 4, 3, 2);

// Optional PWM contrast pin (connect LCD pin 3 V0 to D6 if not using resistors)
const int CONTRAST_PIN = 6;
const int DEFAULT_CONTRAST = 100;

const uint8_t LCD_COLS = 16;
const uint8_t MAX_NAME_LEN = 64;
const uint8_t INPUT_BUF_SIZE = 160;
const unsigned long SCROLL_INTERVAL_MS = 500UL;
const uint16_t SCROLL_PAUSE_TICKS = 10; // 10 * 500ms = 5s delay before scrolling

char inputBuffer[INPUT_BUF_SIZE];
uint8_t bufLen = 0;

bool syncMode = false;
bool clockValid = false;
uint8_t clockHour = 0;
uint8_t clockMinute = 0;
uint8_t clockSecond = 0;
unsigned long lastSecondMs = 0;
unsigned long lastScrollMs = 0;

char currName[MAX_NAME_LEN] = "CalDeska";
char nextName[MAX_NAME_LEN] = "Waiting Sync";
char nextTime[6] = "";
uint16_t tick1 = 0;
uint16_t tick2 = 0;

char lastRow0[17] = "";
char lastRow1[17] = "";

void printPaddedLine(uint8_t row, const char *text) {
  lcd.setCursor(0, row);
  uint8_t i = 0;
  for (; i < LCD_COLS && text[i] != '\0'; i++) {
    lcd.print(text[i]);
  }
  for (; i < LCD_COLS; i++) {
    lcd.print(' ');
  }
}

void updateLineIfChanged(uint8_t row, const char *text, char *lastBuf) {
  char padded[17];
  uint8_t i = 0;
  for (; i < LCD_COLS && text[i] != '\0'; i++) {
    padded[i] = text[i];
  }
  for (; i < LCD_COLS; i++) {
    padded[i] = ' ';
  }
  padded[LCD_COLS] = '\0';

  if (strcmp(padded, lastBuf) != 0) {
    strcpy(lastBuf, padded);
    printPaddedLine(row, padded);
  }
}

void formatScrollWindow(const char *text, uint8_t width, uint16_t tick, char *out) {
  size_t len = strlen(text);
  if (len <= width) {
    for (uint8_t i = 0; i < width; i++) {
      out[i] = (i < len) ? text[i] : ' ';
    }
    out[width] = '\0';
    return;
  }

  const char gap[] = "   ";
  const size_t gapLen = 3;
  size_t cycle = len + gapLen;
  size_t period = cycle + (SCROLL_PAUSE_TICKS > 0 ? SCROLL_PAUSE_TICKS - 1 : 0);
  size_t step = tick % period;
  size_t offset = (step < SCROLL_PAUSE_TICKS) ? 0 : (step - SCROLL_PAUSE_TICKS + 1) % cycle;

  for (uint8_t i = 0; i < width; i++) {
    size_t idx = (offset + i) % cycle;
    out[i] = (idx < len) ? text[idx] : gap[idx - len];
  }
  out[width] = '\0';
}

void renderSyncScreen() {
  char row0[17];
  char row1[17];
  char leftBuf[17];
  char clockBuf[6];

  if (clockValid) {
    char colon = (clockSecond % 2 == 0) ? ':' : ' ';
    snprintf(clockBuf, sizeof(clockBuf), "%02u%c%02u", clockHour, colon, clockMinute);
  } else {
    strcpy(clockBuf, "--:--");
  }

  uint8_t row0NameWidth = LCD_COLS - 5 - 1; // 10 chars
  formatScrollWindow(currName, row0NameWidth, tick1, leftBuf);
  snprintf(row0, sizeof(row0), "%s %s", leftBuf, clockBuf);

  if (nextTime[0] != '\0') {
    uint8_t timeLen = (uint8_t)strlen(nextTime);
    uint8_t row1NameWidth = (LCD_COLS > timeLen + 1) ? (LCD_COLS - timeLen - 1) : 0;
    formatScrollWindow(nextName, row1NameWidth, tick2, leftBuf);
    snprintf(row1, sizeof(row1), "%s %s", leftBuf, nextTime);
  } else {
    formatScrollWindow(nextName, LCD_COLS, tick2, row1);
  }

  updateLineIfChanged(0, row0, lastRow0);
  updateLineIfChanged(1, row1, lastRow1);
}

void copyTruncated(char *dst, const char *src, size_t maxSize) {
  if (maxSize == 0) return;
  strncpy(dst, src, maxSize - 1);
  dst[maxSize - 1] = '\0';
}

void handleSync(char *payload) {
  // Format: HH:MM:SS|curr_name|next_name|next_time
  char *p1 = strchr(payload, '|');
  if (p1 == nullptr) return;
  *p1 = '\0';

  char *p2 = strchr(p1 + 1, '|');
  if (p2 == nullptr) return;
  *p2 = '\0';

  char *p3 = strchr(p2 + 1, '|');
  if (p3 == nullptr) return;
  *p3 = '\0';

  const char *timeStr = payload;
  const char *newCurr = p1 + 1;
  const char *newNext = p2 + 1;
  const char *newNextTime = p3 + 1;

  if (strlen(timeStr) >= 8 && timeStr[2] == ':' && timeStr[5] == ':') {
    int hh = atoi(timeStr);
    int mm = atoi(timeStr + 3);
    int ss = atoi(timeStr + 6);
    if (hh >= 0 && hh < 24 && mm >= 0 && mm < 60 && ss >= 0 && ss < 60) {
      clockHour = (uint8_t)hh;
      clockMinute = (uint8_t)mm;
      clockSecond = (uint8_t)ss;
      clockValid = true;
      lastSecondMs = millis();
    }
  }

  if (strncmp(currName, newCurr, MAX_NAME_LEN - 1) != 0) {
    tick1 = 0;
  }
  if (strncmp(nextName, newNext, MAX_NAME_LEN - 1) != 0 ||
      strncmp(nextTime, newNextTime, sizeof(nextTime) - 1) != 0) {
    tick2 = 0;
  }

  copyTruncated(currName, newCurr, sizeof(currName));
  copyTruncated(nextName, newNext, sizeof(nextName));
  copyTruncated(nextTime, newNextTime, sizeof(nextTime));

  syncMode = true;
  lastScrollMs = millis();
  renderSyncScreen();
}

void handleCommand(char *cmd) {
  if (strncmp(cmd, "CONTRAST:", 9) == 0) {
    int val = constrain(atoi(cmd + 9), 0, 255);
    analogWrite(CONTRAST_PIN, val);
    return;
  }

  if (strncmp(cmd, "SYNC|", 5) == 0) {
    handleSync(cmd + 5);
    return;
  }

  syncMode = false;
  char *sep = strchr(cmd, '|');
  if (sep != nullptr) {
    *sep = '\0';
    updateLineIfChanged(0, cmd, lastRow0);
    updateLineIfChanged(1, sep + 1, lastRow1);
  } else {
    updateLineIfChanged(0, cmd, lastRow0);
    updateLineIfChanged(1, "", lastRow1);
  }
}

void setup() {
  pinMode(CONTRAST_PIN, OUTPUT);
  analogWrite(CONTRAST_PIN, DEFAULT_CONTRAST);

  Serial.begin(9600);
  lcd.begin(16, 2);

  updateLineIfChanged(0, "HI LOL", lastRow0);
  updateLineIfChanged(1, "UWU <3", lastRow1);
}

void loop() {
  while (Serial.available() > 0) {
    char c = (char)Serial.read();
    if (c == '\n') {
      inputBuffer[bufLen] = '\0';
      if (bufLen > 0) {
        handleCommand(inputBuffer);
      }
      bufLen = 0;
    } else if (c != '\r' && bufLen < sizeof(inputBuffer) - 1) {
      inputBuffer[bufLen++] = c;
    }
  }

  unsigned long nowMs = millis();

  if (clockValid) {
    bool secChanged = false;
    while (nowMs - lastSecondMs >= 1000UL) {
      lastSecondMs += 1000UL;
      secChanged = true;
      clockSecond++;
      if (clockSecond >= 60) {
        clockSecond = 0;
        clockMinute++;
        if (clockMinute >= 60) {
          clockMinute = 0;
          clockHour = (clockHour + 1) % 24;
        }
      }
    }
    if (secChanged && syncMode) {
      renderSyncScreen();
    }
  }

  if (syncMode) {
    bool scroll1 = strlen(currName) > (LCD_COLS - 6);
    uint8_t nextWidth = (nextTime[0] != '\0') ? (LCD_COLS - (uint8_t)strlen(nextTime) - 1) : LCD_COLS;
    bool scroll2 = strlen(nextName) > nextWidth;

    if (scroll1 || scroll2) {
      if (nowMs - lastScrollMs >= SCROLL_INTERVAL_MS) {
        while (nowMs - lastScrollMs >= SCROLL_INTERVAL_MS) {
          lastScrollMs += SCROLL_INTERVAL_MS;
          tick1 = scroll1 ? (tick1 + 1) : 0;
          tick2 = scroll2 ? (tick2 + 1) : 0;
        }
        renderSyncScreen();
      }
    } else {
      tick1 = 0;
      tick2 = 0;
      lastScrollMs = nowMs;
    }
  }
}

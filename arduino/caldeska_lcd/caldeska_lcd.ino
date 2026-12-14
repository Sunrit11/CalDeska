#include <LiquidCrystal.h>
#include <stdlib.h>
#include <string.h>

// Wiring: RS=12, E=11, D4=5, D5=4, D6=3, D7=2
LiquidCrystal lcd(12, 11, 5, 4, 3, 2);

// Optional PWM contrast pin (connect LCD pin 3 V0 to D6 if not using resistors)
const int CONTRAST_PIN = 6;
const int DEFAULT_CONTRAST = 100;

char inputBuffer[48];
uint8_t bufLen = 0;

void printPaddedLine(uint8_t row, const char *text) {
  lcd.setCursor(0, row);
  uint8_t i = 0;
  for (; i < 16 && text[i] != '\0'; i++) {
    lcd.print(text[i]);
  }
  for (; i < 16; i++) {
    lcd.print(' ');
  }
}

void handleCommand(char *cmd) {
  if (strncmp(cmd, "CONTRAST:", 9) == 0) {
    int val = constrain(atoi(cmd + 9), 0, 255);
    analogWrite(CONTRAST_PIN, val);
    return;
  }

  char *sep = strchr(cmd, '|');
  if (sep != nullptr) {
    *sep = '\0';
    printPaddedLine(0, cmd);
    printPaddedLine(1, sep + 1);
  } else {
    printPaddedLine(0, cmd);
    printPaddedLine(1, "");
  }
}

void setup() {
  pinMode(CONTRAST_PIN, OUTPUT);
  analogWrite(CONTRAST_PIN, DEFAULT_CONTRAST);

  Serial.begin(9600);
  lcd.begin(16, 2);

  printPaddedLine(0, "HI LOL");
  printPaddedLine(1, "UWU <3");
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
}

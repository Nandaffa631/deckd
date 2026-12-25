# Wiring

Diagram: [wiring.svg](wiring.svg).

## Pins

| Function | Nano pin | Connect to |
|---|---|---|
| Left button | D2 | switch, other side to GND |
| Open button | D3 | switch, other side to GND |
| Right button | D4 | switch, other side to GND |
| OLED SDA | A4 | SDA, I2C address 0x3C |
| OLED SCL | A5 | SCL |
| TFT RST | D8 | through a voltage divider |
| TFT DC | D9 | through a voltage divider |
| TFT CS | D10 | through a voltage divider |
| TFT SDA (MOSI) | D11 | through a voltage divider |
| TFT SCL (SCK) | D13 | through a voltage divider |

The buttons use the Nano's internal pull-ups, so they need no resistors. The
`OUT` and `TF-CS` pins of the TFT module (SD card slot) are not used.

## Voltage dividers (5V to 3.3V)

Each of the five lines from the Nano to the TFT needs one: Nano pin, 1k, then
the junction goes to the TFT pin and through 2k to GND. Make each 2k from two 1k
resistors in series. The OLED and button lines need no divider.

## Button order

In the printed case the switches sit in the order Left, Right, Open, from left
to right. Wire the first position to D2, the second to D4 and the third to D3.

## Power

Use the Nano's 5V pin, not Vin. Feed the VCC of the OLED and TFT according to
each module. Many TFT modules have their own regulator, so read the marking on
the board.

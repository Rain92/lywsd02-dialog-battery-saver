#!/bin/sh
# Builds reader.bin, writer.bin and clockchip.bin (entry point first, linked for 0x07FC4000)
set -e
cd "$(dirname "$0")"
elf="$(mktemp)"; trap 'rm -f "$elf"' EXIT
for n in reader writer clockchip; do
arm-none-eabi-gcc -mcpu=cortex-m0 -mthumb -Os -Wall -Wextra -Werror -fno-jump-tables -ffreestanding -nostdlib \
  -Wl,-e,entry -Wl,--section-start=.entry=0x07FC4000 -Wl,-Ttext=0x07FC4400 -o "$elf" $n.c -lgcc
arm-none-eabi-objcopy -O binary "$elf" $n.bin
done

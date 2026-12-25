/* Starts the stock firmware with the changes of patch.py. This small program goes into the free image slot, so nothing of
 * Xiaomi's has to be sent to a clock. At every start it reads the stock firmware from the other slot into RAM, checks it,
 * applies the changes there and starts it in the same way as the boot loader does.
 *
 * After an installation it is on trial until a phone has set the time. When the clock starts a second time without that, or
 * when anything else is not as expected, it makes its own slot invalid and restarts the clock. Then the boot loader starts the
 * stock firmware as if nothing had happened.
 *
 * Linked by patch.py: .boot runs where the boot loader puts it, the rest where the boot loader itself runs. */
#include <stdint.h>
#include "patches.h"        /* from patch.py: STOCK_SIZE, STOCK_CRC, SLOT_AT, TRIAL_AT, MARK_AT, patches[] */

#define R16(a)       (*(volatile uint16_t *)(a))
#define P0_IN        R16(0x50003000)
#define P0_SET       R16(0x50003002)
#define P0_CLR       R16(0x50003004)
#define P0_MODE(n)   R16(0x50003006 + 2 * (n))
#define CLK_PER      R16(0x50000004)
#define PMU_CTRL     R16(0x50000010)
#define SYS_CTRL     R16(0x50000012)
#define SYS_STAT     R16(0x50000014)
#define WATCHDOG     R16(0x50003100)         /* x 10 ms until it restarts the chip */
#define UNFREEZE     R16(0x50003302)
#define SPI_CTRL     R16(0x50001200)
#define SPI_DATA     R16(0x50001202)
#define SPI_CLEAR    R16(0x50001206)
enum { CLK = 0, CS = 3, DI = 5, DO = 6, OUT = 0x300, IN_PULLUP = 0x100, IN_PULLDOWN = 0x200, TO_SPI_CLK = 7, TO_SPI_DI = 5 };
enum { SPI_CLOCK = 0x800, SPI_ON = 1, SPI_8MHZ = 0x10, SPI_READY = 0x2000 };

#define RAM          ((uint8_t *)0x07FC0000)
#define PRODUCT      0x38000u                /* 70 52, addresses of both slots */
#define DISPLAY_TYPE 0x38401u                /* upper 4 bits. The changes are made for 0 = WF, 1 = LN, 2 = W2, 3 = W3, 6 = A1 */
#define FITS(type)   (0x4F >> ((type) >> 4) & 1)
#define SECTOR       4096u
extern uint8_t IMAGE_SIZE[], MAIN_LOAD[], MAIN_START[], MAIN_END[];      /* from the linker */
/* Two marks in the last bytes of the slot's last sector. Every installation erases them. */
#define MARKS        (((64 + (uint32_t)IMAGE_SIZE + SECTOR - 1) & ~(SECTOR - 1)) - 16)
enum { CONFIRMED, TRIED, NOT_YET = 0xFF };

struct header { uint8_t sig0, sig1, valid, number; uint32_t size, crc; };
struct slots { uint32_t own, here, other; struct header stock; };        /* 1 or 2, addresses, header of the other one */

/* ------------------------------------------------- flash memory: commands bit by bit */
__attribute__((noinline)) uint32_t xfer(uint32_t out)
{
	uint32_t in = 0;

	for (int i = 0; i < 8; i++) {
		if (out & 0x80) P0_SET = 1 << DO; else P0_CLR = 1 << DO;
		out <<= 1;
		P0_SET = 1 << CLK;
		in = in << 1 | (P0_IN >> DI & 1);
		P0_CLR = 1 << CLK;
	}
	return in;
}

static void begin(uint32_t cmd) { P0_CLR = 1 << CS; xfer(cmd); }
static void end(void) { P0_SET = 1 << CS; for (volatile int i = 0; i < 60; i++); }
static void address(uint32_t a) { xfer(a >> 16); xfer(a >> 8); xfer(a); }

__attribute__((noinline)) static void read(uint32_t a, void *to, uint32_t n)
{
	uint8_t *p = to;

	begin(0x03); address(a);
	/* The data with the SPI hardware, as fast as the boot loader: while it is read, the chip takes 10 mA from the batteries. */
	CLK_PER |= SPI_CLOCK;
	SPI_CTRL = SPI_8MHZ;
	SPI_CTRL = SPI_8MHZ | SPI_ON;
	P0_MODE(CLK) = OUT | TO_SPI_CLK; P0_MODE(DI) = TO_SPI_DI;
	while (n--) {
		if (!(n & 255)) WATCHDOG = 255;
		SPI_DATA = 0;
		while (!(SPI_CTRL & SPI_READY));
		SPI_CLEAR = 1;
		*p++ = SPI_DATA;
	}
	P0_MODE(CLK) = OUT; P0_MODE(DI) = IN_PULLUP;
	SPI_CTRL = 0;
	CLK_PER &= ~SPI_CLOCK;
	end();
}

/* Sets one byte to 0, that is possible without erasing. -> did it work? */
static int mark(uint32_t a)
{
	uint8_t now = 1;

	for (int tries = 0; now && tries < 3; tries++) {
		begin(0x06); end();
		begin(0x02); address(a); xfer(0); end();
		for (int i = 0; i < 2000; i++) {
			begin(0x05); uint32_t status = xfer(0); end();
			if (!(status & 1)) break;
		}
		read(a, &now, 1);
	}
	return !now;
}

/* Finds the slot of this program and the other one. -> is it certain? If not, s stays as it was. */
static int find(struct slots *s)
{
	uint32_t slot[3];                                        /* [1] and [2] */
	struct header h[3];

	read(PRODUCT, slot, sizeof slot);
	if ((slot[1] | slot[2]) & ~0x7F000)                      /* beginnings of sectors in 512 kB */
		return 0;
	for (int n = 1; n < 3; n++) read(slot[n], &h[n], sizeof h[n]);
	for (int n = 1; n < 3; n++)
		if (h[n].size == (uint32_t)IMAGE_SIZE && h[3 - n].size != (uint32_t)IMAGE_SIZE) {
			*s = (struct slots){ n, slot[n], slot[3 - n], h[3 - n] };
			return 1;
		}
	return 0;
}

static uint32_t crc32(const uint8_t *p, uint32_t n)
{
	uint32_t table[16], c = ~0u;                             /* 4 bits at a time: 0.1 instead of 0.4 s */

	for (uint32_t i = 0; i < 16; i++) {
		table[i] = i;
		for (int k = 0; k < 4; k++) table[i] = table[i] >> 1 ^ (0xEDB88320 & -(table[i] & 1));
	}
	while (n--) {
		c ^= *p++;
		c = c >> 4 ^ table[c & 15];
		c = c >> 4 ^ table[c & 15];
	}
	return ~c;
}

/* ------------------------------------------------------------------------- the work */
enum { BOOT_ROM = 0, FROM_RAM = 2 };
__attribute__((noreturn)) static void restart(uint32_t from)
{
	P0_MODE(CS) = IN_PULLUP; P0_MODE(CLK) = P0_MODE(DO) = P0_MODE(DI) = IN_PULLDOWN;
	SYS_CTRL = (SYS_CTRL & ~3) | from;
	SYS_CTRL |= 0x8000;
	for (;;);
}

__attribute__((section(".main"), noreturn, used)) void run(void)
{
	struct slots s;
	uint8_t marks[2], type;
	int on_trial, ok;

	UNFREEZE = 8;
	WATCHDOG = 255;
	PMU_CTRL &= ~2;                                          /* power for the pins */
	while (!(SYS_STAT & 8));
	P0_SET = 1 << CS; P0_CLR = 1 << CLK;
	P0_MODE(CS) = OUT; P0_MODE(CLK) = OUT; P0_MODE(DO) = OUT; P0_MODE(DI) = IN_PULLUP;
	for (int i = 0; i < 10; i++) { begin(0xAB); end(); }     /* the flash memory may be asleep */

	/* Any reading may be disturbed. Nothing is written before the own slot is certain, otherwise it could hit the stock firmware. */
	for (int tries = 0; !find(&s); tries++)
		if (tries == 9) restart(BOOT_ROM);

	/* Note the trial before anything else: whatever goes wrong from here on, the next start ends it. */
	for (int tries = 0; tries < 9; tries++) {
		read(s.here + MARKS, marks, sizeof marks);
		on_trial = marks[CONFIRMED] == NOT_YET;
		if (find(&s) && (!on_trial || marks[TRIED] == NOT_YET))      /* FF is also what a chip says that does not answer: is it still there? */
			break;
	}
	ok = !on_trial || (marks[TRIED] == NOT_YET && mark(s.here + MARKS + TRIED));

	for (int tries = 0; ok; tries++) {
		read(DISPLAY_TYPE, &type, 1);
		if (FITS(type) && s.stock.size == STOCK_SIZE && s.stock.crc == STOCK_CRC && s.stock.valid == 0xAA) {
			read(s.other + 64, RAM, STOCK_SIZE);
			WATCHDOG = 255;
			if (crc32(RAM, STOCK_SIZE) == STOCK_CRC)
				break;
		}
		find(&s);
		ok = tries < 5;
	}
	if (!ok) {
		if (mark(s.here + 2))                                /* the valid flag */
			restart(BOOT_ROM);
		/* This flash memory cannot be written? The clock must work anyway: start the other firmware from here, unchanged. */
		uint32_t most = MAIN_START - RAM, size = s.stock.size < most ? s.stock.size : most;
		for (int tries = 0; tries < 6; tries++) {
			read(s.other + 64, RAM, size);
			if (crc32(RAM, size) == s.stock.crc)
				break;
		}
		restart(FROM_RAM);
	}

	for (const uint8_t *p = patches; ; ) {                   /* address and length in one word, bytes */
		uint32_t w = p[0] | p[1] << 8 | p[2] << 16 | (uint32_t)p[3] << 24, n = w >> 18;
		if (!n)
			break;
		uint8_t *to = RAM + (w & 0x3FFFF);
		for (p += 4; n; n--) *to++ = *p++;
	}
	*(volatile uint8_t *)SLOT_AT = s.own;                    /* wireless updates replace this program, never the stock firmware */
	if (on_trial) {
		*(volatile uint32_t *)TRIAL_AT = s.here + MARKS + CONFIRMED;
		*(volatile uint8_t *)MARK_AT = 't';
	}
	restart(FROM_RAM);
}

/* ------------------------------------------------- at the address the boot loader uses */
__attribute__((section(".boot"), noreturn, used)) void reset(void)
{
	uint32_t *to = (uint32_t *)MAIN_START;

	for (const uint32_t *from = (const uint32_t *)MAIN_LOAD; to < (uint32_t *)MAIN_END; ) *to++ = *from++;
	run();
}
__attribute__((section(".boot"), noreturn, used)) static void stop(void) { for (;;); }     /* until the watchdog restarts */

__attribute__((section(".vectors"), used)) static const struct { const void *vectors[4]; char name[16]; } start =
	{ { (void *)0x07FD7B00, reset, stop, stop }, "LYWSD02 starter" };

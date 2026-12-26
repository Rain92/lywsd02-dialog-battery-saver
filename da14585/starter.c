/* Starts the stock firmware with the changes of patch.py. This small program goes into the free image slot, so nothing of
 * Xiaomi's has to be sent to a clock. At every start it reads the stock firmware from the other slot into RAM, checks it,
 * applies the changes there and starts it in the same way as the boot loader does.
 *
 * After an installation it is on trial until a phone has set the time. When the program crashes on trial, the next start
 * leaves out the changes that could depend on the single clock (careful[]). When it crashes after the confirmation, only the
 * next start does.
 * When the clock starts once more without confirmation, when its batteries were out, or when anything else is not as expected,
 * this program makes its own slot invalid and starts the stock firmware unchanged. Only its manufacturer name says why until
 * the next start, which is then the boot loader's, as if nothing had happened.
 *
 * Linked by patch.py: .boot runs where the boot loader puts it, the rest where the boot loader itself runs. */
#include <stdint.h>
#include "patches.h"        /* from patch.py: NOTE_AT, NOTE, NOTE_BEFORE, VERSION, LARGEST, builds[]: for each build of the stock firmware size, checksum, addresses, changes */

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
/* Marks in the last bytes of the slot's last sector. Every installation erases them. */
#define MARKS        (((64 + (uint32_t)IMAGE_SIZE + SECTOR - 1) & ~(SECTOR - 1)) - 16)
enum { CONFIRMED, TRIED, CAREFUL, COUNT, NOT_YET = 0xFF };
#define TIME         0x07FD4660u             /* of the program that ran before the start, seconds since 1970 */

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

/* Why something did not work: a letter and two numbers of 21 bits, docs/index.html translates them.
 * C  the program crashed. Lower 17 bits: PLACE() where it was and where that was called from, upper 4: the time, lower 8 bits
 * S  it was restarted in another way: the time, upper 11 and lower 21 bits. In both cases the last second it counted
 * P  the power was gone
 * F  another firmware in the other slot: size, checksum (its lower 21 bits)
 * D  another display: type
 * W  the flash memory cannot be written */
struct reason { uint32_t what, a, b; };
#define PLACE(a)     (((a) >> 1 & 0xFFFF) | ((a) >= 0x07FC0000 ? 0x10000 : 0))      /* RAM or ROM, address / 2 */

static void apply(const uint8_t *p)
{
	for (;;) {                                               /* address and length in one word, bytes */
		uint32_t w = p[0] | p[1] << 8 | p[2] << 16 | (uint32_t)p[3] << 24, n = w >> 18;
		if (!n)
			return;
		uint8_t *to = RAM + (w & 0x3FFFF);
		for (p += 4; n; n--) *to++ = *p++;
	}
}

/* 14 characters in place of the manufacturer's name: L, state, version, reason */
static void tell(uint8_t *name, uint32_t state, const struct reason *r)
{
	uint32_t a = r->a, b = r->b & 0x1FFFFF;

	for (int i = 0; i < 6; i++) name[i] = VERSION[i];
	name[1] = state;
	name[6] = r->what;
	for (int i = 13; i > 6; i--) {
		name[i] = '0' + (b & 63);
		b = b >> 6 | (a & 63) << 15;
		a >>= 6;
	}
}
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
	struct reason why;
	uint8_t marks[COUNT], type;
	int on_trial, second, ok;
	const struct build *b = 0;
	uint32_t note[3], time = *(volatile uint32_t *)TIME;

	for (int i = 0; i < 3; i++) note[i] = ((volatile uint32_t *)NOTE_AT)[i];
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
	/* How did it end before this start? Is its memory still there? */
	why = note[0] == NOTE ? (struct reason){ 'C', PLACE(note[1]) | (time >> 4 & 15) << 17, PLACE(note[2]) | (time & 15) << 17 }
	    : note[0] == NOTE_BEFORE ? (struct reason){ 'S', time >> 21, time } : (struct reason){ 'P', 0, 0 };
	ok = 1;
	second = why.what == 'C';                                /* crashed although it is confirmed: careful until the next start */
	if (on_trial) {
		second = 0;
		if (marks[TRIED] != NOT_YET)                         /* it did not reach the confirmation */
			ok = second = why.what != 'P' && marks[CAREFUL] == NOT_YET;
		if (ok && !mark(s.here + MARKS + (second ? CAREFUL : TRIED)))
			ok = 0, why = (struct reason){ 'W', 0, 0 };
	}

	for (int tries = 0; ok; tries++) {
		struct reason r = { 'D', 0, 0 };
		read(DISPLAY_TYPE, &type, 1);
		r.a = type;
		if (FITS(type)) {
			read(s.other + 64, RAM, LARGEST);                /* what counts is the program, not what its header says */
			for (uint32_t i = 0; s.stock.valid == 0xAA && i < sizeof builds / sizeof *builds; i++) {
				WATCHDOG = 255;
				if (crc32(RAM, builds[i].size) == builds[i].crc)
					b = &builds[i];
			}
			if (b)
				break;
			r = (struct reason){ 'F', s.stock.size, s.stock.crc };
		}
		find(&s);
		if (tries >= 5)
			ok = 0, why = r;
	}
	if (!ok) {
		static const char name[] = "miaomiaoce.c";             /* its beginning */
		int marked = mark(s.here + 2), good = 0;             /* the valid flag */
		uint32_t most = MAIN_START - RAM, size = s.stock.size < most ? s.stock.size : most;

		for (int tries = 0; !good && tries < 6; tries++) {
			read(s.other + 64, RAM, size);
			WATCHDOG = 255;
			good = crc32(RAM, size) == s.stock.crc;
		}
		if (!good && marked)
			restart(BOOT_ROM);                               /* the boot loader decides */
		for (uint8_t *p = RAM; good && p < RAM + size - 14; p++) {
			int n = 0;
			while (n < 12 && p[n] == name[n]) n++;
			if (n == 12)
				tell(p, 'x', &why);
		}
		restart(FROM_RAM);                                   /* also when this flash memory cannot be written: the clock must work */
	}

	apply(b->patches);
	*(volatile uint32_t *)NOTE_AT = NOTE_BEFORE;
	*(volatile uint8_t *)b->slot_at = s.own;                 /* wireless updates replace this program, never the stock firmware */
	if (on_trial) {
		*(volatile uint32_t *)b->trial_at = s.here + MARKS + CONFIRMED;
		((uint8_t *)b->name_at)[1] = 't';
	}
	if (second || marks[CAREFUL] != NOT_YET) {
		apply(b->careful);
		if (second)
			tell((uint8_t *)b->name_at, on_trial ? 't' : 'L', &why);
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
